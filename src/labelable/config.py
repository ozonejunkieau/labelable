"""Configuration management for Labelable."""

import ipaddress
import logging
import os
from pathlib import Path

import aiohttp
import yaml
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from labelable.models.printer import HAConnection, PrinterConfig, PrinterType
from labelable.models.template import TemplateConfig

logger = logging.getLogger(__name__)


class TemplateLoadResult(BaseModel):
    """Result of loading templates, including any warnings."""

    templates: dict[str, TemplateConfig] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class CloudflareQueueConfig(BaseModel):
    """Configuration for the Cloudflare Queue consumer."""

    enabled: bool = False
    account_id: str = ""
    queue_id: str = ""
    # API token with Queue Read permission. Leave blank to read from
    # the LABELABLE_CF_API_TOKEN environment variable instead.
    api_token: str = ""
    poll_interval_seconds: int = 5
    batch_size: int = 10
    # How long (ms) a pulled message is hidden before re-delivery if not acked
    visibility_timeout_ms: int = 30_000
    # How long a message is held back after a retry (printer offline, no
    # compatible printer). Without a delay Cloudflare redelivers at once,
    # which spun the consumer and used up the queue's max_retries in seconds.
    retry_delay_seconds: int = 60


class AppConfig(BaseModel):
    """Application configuration loaded from config.yaml."""

    queue_timeout_seconds: int = 300
    templates_dir: Path = Path("./templates")
    fonts_dir: Path = Path("./fonts")
    printers: list[PrinterConfig] = Field(default_factory=list)

    @field_validator("ingress_trusted_proxies")
    @classmethod
    def _valid_proxies(cls, proxies: list[str]) -> list[str]:
        for entry in proxies:
            try:
                ipaddress.ip_network(entry.strip(), strict=False)
            except ValueError as e:
                raise ValueError(f"ingress_trusted_proxies: {entry!r} is not an IP address or CIDR range") from e
        return proxies

    @field_validator("printers")
    @classmethod
    def _unique_printer_names(cls, printers: list[PrinterConfig]) -> list[PrinterConfig]:
        # A duplicate used to overwrite the first silently, while the queue
        # kept the first's worker: jobs rendered for one printer printed on the other
        seen: set[str] = set()
        for printer in printers:
            if printer.name in seen:
                raise ValueError(f"duplicate printer name '{printer.name}'")
            seen.add(printer.name)
        return printers

    # User mapping: HA user ID -> display name
    user_mapping: dict[str, str] = Field(default_factory=dict)
    default_user: str = ""
    # API key for external access (optional, if not set API is open)
    api_key: str | None = None
    # Enable automatic Google Fonts downloading
    download_google_fonts: bool = False
    # Enable MCP server (mounted at /mcp). Requires api_key: without one MCP is not mounted.
    mcp_enabled: bool = False
    # Register the create_template / update_template MCP tools (off: MCP can only read and print)
    mcp_allow_template_writes: bool = False
    # Peers (IPs or CIDR ranges) trusted to send X-Ingress-Path, i.e. the Home Assistant
    # ingress proxy. The header is ignored from anyone else, or off the ingress port.
    ingress_trusted_proxies: list[str] = Field(default_factory=lambda: ["172.30.32.2"])
    # Cloudflare Queue consumer (receive-only)
    cloudflare_queue: CloudflareQueueConfig = Field(default_factory=CloudflareQueueConfig)


class Settings(BaseSettings):
    """Environment-based settings."""

    model_config = SettingsConfigDict(
        env_prefix="LABELABLE_",
        env_file=".env",
        extra="ignore",
    )

    config_file: Path = Path("config.yaml")
    host: str = "0.0.0.0"
    port: int = 7979
    debug: bool = False
    show_user_debug: bool = True  # Show HA user ID on home page for debugging user_mapping
    ssl_certfile: Path | None = None
    ssl_keyfile: Path | None = None
    ssl_port: int = 7980  # Separate port for HTTPS when running dual HTTP+HTTPS
    # Overrides templates_dir in config.yaml when set. The HA add-on sets it
    # from its templates_dir option, which otherwise had no effect.
    templates_dir: Path | None = None


def load_config(config_path: Path) -> AppConfig:
    """Load application configuration from YAML file."""
    data: dict = {}
    if config_path.exists():
        with open(config_path) as f:
            data = yaml.safe_load(f) or {}

    # Handle None values for list/dict fields (YAML returns None for empty keys)
    if data.get("printers") is None:
        data["printers"] = []
    if data.get("user_mapping") is None:
        data["user_mapping"] = {}
    if settings.templates_dir is not None:
        data["templates_dir"] = settings.templates_dir

    return AppConfig.model_validate(data)


def _extract_fonts_from_template(template: TemplateConfig) -> set[str]:
    """Extract all font names used by a template's elements."""
    from labelable.models.template import TextElement

    fonts: set[str] = set()
    for element in template.elements:
        if isinstance(element, TextElement) and element.font:
            fonts.add(element.font)
    return fonts


def _validate_template_fonts(
    template: TemplateConfig,
    fonts_dir: Path,
) -> list[str]:
    """Validate that all fonts required by a template are available.

    Args:
        template: Template to validate.
        fonts_dir: Directory containing downloaded fonts.

    Returns:
        List of missing font names.
    """
    from labelable.models.template import TextElement
    from labelable.templates.fonts import FontManager

    missing: list[str] = []
    font_manager = FontManager(custom_paths=[fonts_dir] if fonts_dir.exists() else None)

    for element in template.elements:
        if not isinstance(element, TextElement) or not element.font:
            continue

        font_name = element.font
        # Check if font can be found
        font_path = font_manager._find_font(font_name)
        if font_path is None:
            missing.append(font_name)

    return missing


def missing_template_fonts(
    template: TemplateConfig, fonts_dir: Path | None, download_google_fonts: bool = False
) -> list[str]:
    """Fonts an image template needs that aren't available, after an optional download.

    The same check load_templates applies at startup, for templates created
    or updated through the API, which used to skip it and then render with
    the PIL fallback font.
    """
    from labelable.models.template import EngineType

    if template.engine != EngineType.IMAGE or not fonts_dir:
        return []
    if download_google_fonts:
        fonts = _extract_fonts_from_template(template)
        if fonts:
            fonts_dir.mkdir(parents=True, exist_ok=True)
            _download_missing_fonts(fonts, fonts_dir)
    return _validate_template_fonts(template, fonts_dir)


def load_templates(
    templates_dir: Path,
    fonts_dir: Path | None = None,
    download_google_fonts: bool = False,
) -> TemplateLoadResult:
    """Load all template configurations from the templates directory.

    Args:
        templates_dir: Directory containing template YAML files.
        fonts_dir: Directory for storing/loading fonts.
        download_google_fonts: If True, attempt to download missing fonts from Google Fonts.

    Returns:
        TemplateLoadResult with templates dict and any warnings.
    """
    result = TemplateLoadResult()
    pending_templates: list[tuple[Path, TemplateConfig]] = []

    if not templates_dir.exists():
        return result

    # First pass: load all templates and collect font requirements
    all_fonts: set[str] = set()
    for template_file in templates_dir.glob("*.yaml"):
        # Skip example/reference templates (files starting with underscore)
        if template_file.name.startswith("_"):
            continue

        try:
            with open(template_file) as f:
                data = yaml.safe_load(f)
            if data:
                template = TemplateConfig.model_validate(data)
                pending_templates.append((template_file, template))
                all_fonts.update(_extract_fonts_from_template(template))
        except Exception as e:
            # Log but don't fail on individual template errors
            logger.warning(f"Failed to load template {template_file}: {e}")

    # Download missing Google Fonts if enabled
    if download_google_fonts and fonts_dir and all_fonts:
        fonts_dir.mkdir(parents=True, exist_ok=True)
        _download_missing_fonts(all_fonts, fonts_dir)

    # Second pass: validate fonts and add templates
    for _template_file, template in pending_templates:
        # Only validate fonts for image engine templates
        from labelable.models.template import EngineType

        if template.engine == EngineType.IMAGE and fonts_dir:
            missing_fonts = _validate_template_fonts(template, fonts_dir)
            if missing_fonts:
                fonts_str = ", ".join(missing_fonts)
                logger.error(f"Template '{template.name}' requires missing fonts: {fonts_str}. Skipping template.")
                # Add warning for UI if download_google_fonts is not enabled
                if not download_google_fonts:
                    result.warnings.append(
                        f"Template '{template.name}' skipped: missing fonts ({fonts_str}). "
                        f"Enable 'download_google_fonts: true' in config.yaml to auto-download Google Fonts."
                    )
                else:
                    result.warnings.append(
                        f"Template '{template.name}' skipped: fonts not available ({fonts_str}). "
                        f"These may not be valid Google Fonts."
                    )
                continue

        result.templates[template.name] = template

    return result


def _download_missing_fonts(fonts: set[str], fonts_dir: Path) -> None:
    """Download missing fonts from Google Fonts.

    Args:
        fonts: Set of font names to check/download.
        fonts_dir: Directory to store downloaded fonts.
    """
    from labelable.templates.fonts import FontManager
    from labelable.templates.google_fonts import (
        ensure_google_fonts,
        get_font_family_from_name,
    )

    font_manager = FontManager(custom_paths=[fonts_dir])

    # Collect Google Font families to download
    families_to_download: set[str] = set()
    for font_name in fonts:
        # Check if font is already available
        if font_manager._find_font(font_name) is not None:
            continue

        # Try to determine Google Font family name
        family = get_font_family_from_name(font_name)
        if family:
            families_to_download.add(family)

    if not families_to_download:
        return

    # Download missing fonts
    try:
        downloaded = ensure_google_fonts(list(families_to_download), fonts_dir)
        if downloaded:
            logger.info(f"Downloaded Google Font families: {', '.join(downloaded)}")
            # Clear font manager cache so it finds new fonts
            font_manager.clear_cache()
    except Exception as e:
        logger.error(f"Failed to download Google Fonts: {e}")


async def discover_ha_printers() -> list[PrinterConfig]:
    """Discover printers from HA zebra_printer integration.

    This function queries the Home Assistant API to find any printers
    managed by the zebra_printer integration and returns them as
    PrinterConfig objects with HA connections.

    Detection strategy:
    Look for sensor.*_language entities which are unique to zebra_printer.
    The entity name gives us the device name, and the state gives us the protocol.
    """
    supervisor_token = os.environ.get("SUPERVISOR_TOKEN")
    if not supervisor_token:
        logger.info("SUPERVISOR_TOKEN not set, skipping HA printer discovery")
        return []

    headers = {"Authorization": f"Bearer {supervisor_token}"}
    base_url = "http://supervisor/core/api"

    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            # Get entity states to find zebra_printer sensors
            logger.debug(f"Querying HA states: {base_url}/states")
            async with session.get(f"{base_url}/states") as resp:
                if resp.status != 200:
                    text = await resp.text()
                    logger.warning(f"Failed to query HA states: {resp.status} - {text}")
                    return []
                states = await resp.json()
                logger.debug(f"States API returned {len(states)} entities")

        printers = []
        seen_devices = set()

        for state in states:
            entity_id = state.get("entity_id", "")

            # Look for language sensors from zebra_printer integration
            # Format: sensor.{device_name}_language
            if not entity_id.startswith("sensor.") or not entity_id.endswith("_language"):
                continue

            # Extract device name from entity ID
            # sensor.my_printer_language -> my_printer
            device_name = entity_id[7:-9]  # Remove "sensor." prefix and "_language" suffix
            if device_name in seen_devices:
                continue
            seen_devices.add(device_name)

            # Get printer type from language sensor value
            language = (state.get("state") or "").upper()
            if language == "EPL2":
                printer_type = PrinterType.EPL2
            elif language == "ZPL":
                printer_type = PrinterType.ZPL
            else:
                logger.warning(f"Unknown printer language '{language}' for {device_name}, defaulting to ZPL")
                printer_type = PrinterType.ZPL

            # Use the device name as the device_id for service calls
            # The HA service will need to look up the actual device from this
            printers.append(
                PrinterConfig(
                    name=f"ha-{device_name}",
                    type=printer_type,
                    connection=HAConnection(device_id=device_name),
                )
            )
            logger.info(f"Discovered HA printer: {device_name} (type={printer_type})")

        if not printers:
            logger.info("No zebra_printer devices found in HA states")
        else:
            logger.info(f"Discovered {len(printers)} printer(s) from HA integration")

        return printers

    except Exception as e:
        logger.warning(f"Error during HA printer discovery: {e}", exc_info=True)
        return []


async def load_config_async(config_path: Path) -> AppConfig:
    """Load application configuration with HA auto-discovery.

    This is an async version of load_config that also attempts to
    discover printers from the Home Assistant zebra_printer integration
    if no printers are configured.
    """
    config = load_config(config_path)

    # If no printers configured, try HA auto-discovery
    if not config.printers:
        config.printers = await discover_ha_printers()

    return config


# Global settings instance
settings = Settings()
