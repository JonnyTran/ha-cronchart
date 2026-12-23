# ha-cronchart

Home Assistant integration: poll any HTTP API on a cron schedule, keep only the rows a chart needs, draw them with [apexcharts-card](https://github.com/RomRider/apexcharts-card). One YAML document per chart; the dashboard only names the chart.

## Install

Built and tested for Home Assistant 2026.12.

1. Add this repository: **Settings > Marketplace > Add from link**, `https://github.com/JonnyTran/ha-cronchart`, type **Integration** (the Marketplace asks for a GitHub connection). With HACS: **Custom repositories**, category **Integration**.
2. Install **Cronchart** and **apexcharts-card** (a Dashboard item) from there.
3. Restart Home Assistant.
4. **Settings > Devices & services > Add integration > Cronchart**. Enter a name, the base URL and the credentials. One entry per API.
5. Reload the browser page, so that the card is loaded.

Give the connection the same name as its chart, e.g. `earthquakes`: then that is the only name you need. When several charts share one connection, add `connection: <its name>` to each; a connection named `My API` is `connection: my_api`.

## Charts

### GET: earthquakes

Connection `earthquakes`, URL `https://earthquake.usgs.gov`, no credentials.

<!-- example:get -->
```yaml
chart: earthquakes                 # also the connection and the dashboard card
resource: /fdsnws/event/1/query
params: {format: geojson, minmagnitude: 5.5, starttime: "{{ cursor }}"}
cron: "*/15 * * * *"
cursor:
  select: $.features[*].properties.time   # newest value is saved
  format: iso                             # how {{ cursor }} is sent
  lag: 1h
select: $.features[*].properties          # the list of records
map: {x: time, y: mag, split_by: magType, label: place}
variables:
  title: $.metadata.title
card:
  graph_span: 14d
  header: {show: true, title: "[[[ return variables.title ]]]"}
```

### POST: daily candles

Connection `hyperliquid`, URL `https://api.hyperliquid.xyz`, no credentials.

<!-- example:post -->
```yaml
chart: btc_daily
connection: hyperliquid            # shared by several charts
resource: /info
method: POST
payload:                           # a mapping is sent as a JSON body
  type: candleSnapshot
  req: {coin: BTC, interval: 1d, startTime: "{{ cursor }}", endTime: "{{ now }}"}
cron: "5 * * * *"
cursor: {select: "$[*].t", format: ms, align: day}
select: $[*]
jq: map(.o |= tonumber | .h |= tonumber | .l |= tonumber | .c |= tonumber)
map:
  x: t
  y: {price: [o, h, l, c]}
card:
  graph_span: 30d
  series:
    - {name: price, type: candlestick}
```

Other keys: `headers` (not for secrets), `timeout` (seconds, 10), `keep` (how long rows are stored, when the card's range does not say), `variables`. `{{ cursor }}` and `{{ now }}` work in `params` and `payload` at any depth. `cursor.format` is `iso`, `date`, `s`, `ms` or `raw` (needs `initial_value`). Everything under `card` is apexcharts-card; without `series`, one is made per stored series. A series without `entity` is matched to stored data by `id`, else `name`.

## Dashboard

```yaml
type: custom:cronchart-card
chart: earthquakes
```

## Editing in Home Assistant

**Settings > Devices & services > Cronchart**, then **Configure** on the connection: pick a chart (when it has more than one) and edit its YAML. Creating and deleting charts goes through ha_mcp.

## Editing through ha_mcp

Admin only. `entry_id` is any cronchart connection. Agents get the chart format and the steps from `ha_get_integration(entry_id, include_ws_commands=True)`, so they do not need this README.

```text
ha_set_integration(entry_id, ws_command="cronchart/preview",       ws_data={"yaml": "..."})   # runs once, saves nothing
ha_set_integration(entry_id, ws_command="cronchart/charts/create", ws_data={"yaml": "..."})
ha_set_integration(entry_id, ws_command="cronchart/charts/list")
ha_set_integration(entry_id, ws_command="cronchart/charts/update", ws_data={"chart_id": "earthquakes", "yaml": "..."})
ha_set_integration(entry_id, ws_command="cronchart/charts/delete", ws_data={"chart_id": "earthquakes"})
```

Open dashboards follow new rows and template edits without a reload.

## Label recipes

Axis titles and units from the response (`variables: {currency: $.meta.currency}`):

```yaml
card:
  yaxis:
    - apex_config:
        title: {text: "[[[ return variables.currency ]]]"}
        labels: {formatter: "[[[ return v => v + ' ' + variables.currency ]]]"}
```

A text on each point (`map: {..., label: note}`):

```yaml
card:
  all_series_config: {show: {datalabels: true}}
  apex_config:
    dataLabels:
      formatter: "[[[ return (v, o) => o.w.config.series[o.seriesIndex].data[o.dataPointIndex]?.[2]?.label ?? v ]]]"
```

Text categories on the x axis (`variables: {labels: "$.data[*].category"}`, `x` still has to be a date):

```yaml
card:
  series:
    - name: cat
      type: column
      data_generator: |
        const w = (end - start) / rows.length;
        return rows.map(([, v], i) => [+start + (i + 0.5) * w, v]);
  apex_config:
    xaxis:
      type: numeric
      tickAmount: 6     # 2 x number of labels
      labels:
        formatter: |
          [[[ return (v, ts, o) => {
            const { minX, maxX } = o?.w?.globals ?? {};
            return variables.labels[Math.floor((v - minX) / (maxX - minX) * variables.labels.length)] ?? '';
          } ]]]
```

## Limits

Requests

- `cursor.format` is what is **sent** to the API. Values read from the response may be ISO text or epoch seconds or milliseconds whatever it is (numbers inside text only with `s` or `ms`).
- `resource` is a path below the connection's URL. Redirects are refused.
- No pagination: an API that returns newest first and truncates can leave gaps.
- Responses and `jq` output are capped at 10 MB; `jq` has 5 seconds and 256 MB.
- `align` uses UTC days. If the API's days follow another zone, set `lag: 1d`. Dates without a zone are read in Home Assistant's time zone.

Secrets

- Enter an API key in the connection form (headers, query parameters or basic auth), not in the chart YAML. It is added to every request. `!secret` and templates are not supported.
- Do not put secrets in the base URL path; use headers, query parameters or basic auth.
- Secrets under 4 characters are not removed from output.
- Home Assistant stores credentials in plaintext, and they are visible while typed into the form.
- Chart YAML holds JavaScript that runs in every viewer's browser, so only admins can write it. Every logged-in user can read every chart.

Charts

- Line, area, column, scatter, candlestick, range area, pie, donut, radial bar. Not timeline, heatmap, treemap or radar.
- Pie, donut and radial bar show the last point of each series.
- `transform` is ignored by apexcharts for this data and is rejected; use `data_generator` with `rows`.
- Shortening `graph_span` deletes older rows at the next fetch. `keep` prevents it.
- `range_selector`, `compare`, `energy_date_selection` and `sync` have no fixed range, so they need `keep`.
- Renamed series stay until they age out. Delete and recreate the chart to clear them.
- A chart cannot be renamed: delete it and create it again.
- After renaming a chart's sensor entity, reload open dashboards.

## Uninstall

1. Delete every chart (`cronchart/charts/delete`), then every connection.
2. Remove Cronchart in the Marketplace or HACS and restart.
3. Delete `/config/cronchart.db` and `/config/.storage/cronchart.charts`.

## Development

```sh
uv venv --python 3.14 && uv pip install -r requirements_test.txt
.venv/bin/pytest
```
