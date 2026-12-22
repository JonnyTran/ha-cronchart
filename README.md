# ha-cronchart

Home Assistant custom integration: poll any HTTP API on a cron schedule, store only the rows a chart needs, draw them with [apexcharts-card](https://github.com/RomRider/apexcharts-card).

Work in progress; not installable yet.

## Development

```sh
uv venv --python 3.14 && uv pip install -r requirements_test.txt
.venv/bin/pytest
```
