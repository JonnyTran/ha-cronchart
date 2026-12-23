"""Connection form and reauth."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_HEADERS,
    CONF_NAME,
    CONF_PARAMS,
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    ObjectSelector,
    SelectSelector,
    SelectSelectorConfig,
    TemplateSelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import slugify
from yarl import URL

from .const import DATA_CHARTS, DOMAIN
from .document import _stored

HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")

SECRETS_SCHEMA = {
    probatio.Optional(CONF_HEADERS): ObjectSelector(),
    probatio.Optional(CONF_PARAMS): ObjectSelector(),
    probatio.Optional(CONF_USERNAME): TextSelector(),
    probatio.Optional(CONF_PASSWORD): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
}


class YamlSelector(TemplateSelector):
    """HA's only code editor for text; it highlights YAML."""

    def __call__(self, data: Any) -> str:
        # not a template: JavaScript in a chart may not parse as Jinja
        return cv.string(data)

    def serialize(self) -> dict[str, Any]:
        # preview would add a button that renders the text as a template
        return {"selector": {self.selector_type: {"preview": False}}}


YAML_SCHEMA = probatio.Schema({probatio.Required("yaml"): YamlSelector()})
USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_NAME): TextSelector(),
        probatio.Required(CONF_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
        **SECRETS_SCHEMA,
    }
)


def _valid_url(value: str) -> bool:
    try:
        url = URL(value)
        url.port  # noqa: B018 - raises on a bad port
    except ValueError:
        return False
    # yarl drops empty userinfo, query and fragment, so look for the delimiters
    return (
        url.scheme in ("http", "https")
        and bool(url.host)
        and not set("?#") & set(value)
        and "@" not in value.partition("//")[2].partition("/")[0]
        and not any(c.isspace() for c in value)
    )


def _mapping(value: Any) -> dict[str, str] | None:
    """Return a str -> str mapping, or None if the input is not one."""
    if value is None or value == "":
        return {}
    if not isinstance(value, dict) or not all(
        isinstance(k, str)
        and k
        and isinstance(v, (str, int, float))
        and not isinstance(v, bool)
        for k, v in value.items()
    ):
        return None
    return {k: str(v) for k, v in value.items()}


def _secrets(user_input: dict[str, Any], errors: dict[str, str]) -> dict[str, Any]:
    """Validate and normalize the secret fields, filling errors."""
    headers = _mapping(user_input.get(CONF_HEADERS))
    params = _mapping(user_input.get(CONF_PARAMS))
    username = user_input.get(CONF_USERNAME, "")
    password = user_input.get(CONF_PASSWORD, "")
    # aiohttp puts a rejected header value into its error text
    if headers is None or not all(
        HEADER_NAME.fullmatch(k) and not set("\r\n\0") & set(v)
        for k, v in headers.items()
    ):
        errors[CONF_HEADERS] = "invalid_headers"
    if params is None:
        errors[CONF_PARAMS] = "invalid_params"
    if ":" in username:
        errors[CONF_USERNAME] = "invalid_username"
    if (username or password) and any(
        k.lower() == "authorization" for k in headers or {}
    ):
        errors["base"] = "auth_conflict"
    return {
        CONF_HEADERS: headers,
        CONF_PARAMS: params,
        CONF_USERNAME: username,
        CONF_PASSWORD: password,
    }


class CronchartConfigFlow(ConfigFlow, domain=DOMAIN):
    """One config entry per API connection."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ChartOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            url = user_input[CONF_URL].strip()
            # slugify returns "unknown" when nothing usable is left
            connection_id = slugify(name)
            if connection_id in ("", "unknown"):
                errors[CONF_NAME] = "invalid_name"
            if not _valid_url(url):
                errors[CONF_URL] = "invalid_url"
            secrets = _secrets(user_input, errors)
            if not errors:
                await self.async_set_unique_id(connection_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=name, data={CONF_URL: url, **secrets}
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace all secrets; the stored ones are never sent to the form."""
        errors: dict[str, str] = {}
        if user_input is not None:
            secrets = _secrets(user_input, errors)
            if not errors:
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data_updates=secrets
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=probatio.Schema(SECRETS_SCHEMA),
            errors=errors,
        )


STARTER = """chart: new_chart
connection: {connection}
path: /items
cron: "0 * * * *"
select: $.data[*]
map:
  x: date
  y: value
card:
  graph_span: 7d
"""


class ChartOptionsFlow(OptionsFlow):
    """Create a chart on the connection, or edit the YAML of one of its charts."""

    _chart_id: str

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if not self.hass.data[DATA_CHARTS].ids(self.config_entry.unique_id):
            return await self.async_step_create()
        return self.async_show_menu(step_id="init", menu_options=["create", "pick"])

    async def async_step_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        ids = self.hass.data[DATA_CHARTS].ids(self.config_entry.unique_id)
        if not ids:
            return self.async_abort(reason="no_charts")
        if user_input is None and len(ids) > 1:
            selector = SelectSelector(SelectSelectorConfig(options=ids))
            return self.async_show_form(
                step_id="pick",
                data_schema=probatio.Schema({probatio.Required("chart"): selector}),
            )
        self._chart_id = user_input["chart"] if user_input else ids[0]
        return await self.async_step_edit()

    async def async_step_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        charts = self.hass.data[DATA_CHARTS]
        errors: dict[str, str] = {}
        error = ""
        if user_input is not None:
            try:
                await charts.async_update_item(self._chart_id, user_input)
            except (HomeAssistantError, ValueError) as err:
                errors["base"] = "invalid_chart"
                error = str(err)
            else:
                return self.async_create_entry(data=dict(self.config_entry.options))
        elif self._chart_id not in charts.data:
            return self.async_abort(reason="no_charts")
        return self.async_show_form(
            step_id="edit",
            data_schema=self.add_suggested_values_to_schema(
                YAML_SCHEMA, user_input or {"yaml": charts.data[self._chart_id]["yaml"]}
            ),
            errors=errors,
            description_placeholders={"chart": self._chart_id, "error": error},
        )

    async def async_step_create(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        connection = self.config_entry.unique_id
        errors: dict[str, str] = {}
        error = ""
        if user_input is not None:
            try:
                doc = _stored(user_input)
                # otherwise the chart would land on another connection, or none
                if doc and doc["connection"] != connection:
                    raise ValueError(f"'connection' must be {connection!r}")
                await self.hass.data[DATA_CHARTS].async_create_item(user_input)
            except (HomeAssistantError, ValueError) as err:
                errors["base"] = "invalid_chart"
                error = str(err)
            else:
                return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="create",
            data_schema=self.add_suggested_values_to_schema(
                YAML_SCHEMA,
                user_input or {"yaml": STARTER.format(connection=connection)},
            ),
            errors=errors,
            description_placeholders={"error": error},
        )
