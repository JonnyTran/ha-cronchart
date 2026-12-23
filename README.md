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
path: /fdsnws/event/1/query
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
path: /info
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

### Snapshot of several requests: spending against budget

Without `map` a chart keeps no history: it shows the newest records, which need no dates. `requests` sends several requests. A `path` below the connection's URL gets its credentials. A whole URL, e.g. `path: https://api.example.com/rates`, gets none, so charts can join in any API that needs no key. `jq` then gets one object, `{spending: <response>, budget: <response>}`, and joins them into one record per row. If a request fails, the last good data stays.

<!-- example:snapshot -->
```yaml
chart: spending
connection: my_budget
requests:
  spending: {path: /spending}      # {"items": [{"id": 1, "name": "Food", "spent": 410, "normal": 500}]}
  budget: {path: /budget, params: {per_page: 100}}   # {"items": [{"id": 1, "amount": 600}]}
cron: "15 */3 * * *"
jq: |
  (.budget.items | map({(.id | tostring): .amount}) | add // {}) as $budget
  | .spending.items | map({name, spent, normal, budget: $budget[.id | tostring]})
card:
  header: {show: true, title: "[[[ return 'Spent $' + variables.records.reduce((sum, r) => sum + r.spent, 0) + ' this month' ]]]"}
  modern_tooltip: {enabled: false}
  series:
    - name: spent
      type: column
      show: {in_header: false}
      data_generator: |                # rows is variables.records
        const mark = (name, value, style) => value ? [{name, value, ...style}] : [];
        return rows.map(r => ({
          x: `${r.name}  $${r.spent}`,
          y: r.spent,
          fillColor: 'var(--primary-color)',
          goals: [
            ...mark('normal', r.normal, {strokeColor: 'var(--primary-text-color)', strokeWidth: 6, strokeHeight: 0, strokeLineCap: 'round'}),
            ...mark('budget', r.budget, {strokeColor: '#ff9800', strokeWidth: 2, strokeHeight: 8}),
          ],
        }));
  apex_config:
    chart: {type: bar, height: "[[[ return variables.records.length * 22 + 75 ]]]"}
    subtitle: {text: "Dot: normal by today. Orange line: budget.", style: {color: var(--secondary-text-color)}}
    plotOptions: {bar: {horizontal: true, barHeight: 55%}}
    grid: {show: false}
    legend: {show: false}
    dataLabels: {enabled: false}
    xaxis: {type: category, labels: {show: false}, axisBorder: {show: false}, axisTicks: {show: false}}
    yaxis: {labels: {minWidth: 200, maxWidth: 240}}
    tooltip: {x: {show: false}, y: {formatter: "[[[ return v => '$' + v ]]]"}}
  responsive:
    - breakpoint: 480                  # while the card is narrower than 480 pixels
      options:
        apex_config:
          yaxis: {labels: {minWidth: 120, maxWidth: 150, style: {fontSize: 11px}}}
```

Other keys: `headers` (not for secrets), `timeout` (seconds, 10), `keep` (how long rows are stored, when the card's range does not say), `variables`. `select` and `jq` are optional: `jq` gets the list from `select`, or without `select` the whole response. `{{ cursor }}` and `{{ now }}` work in `params` and `payload` at any depth. `cursor.format` is `iso`, `date`, `s`, `ms` or `raw` (needs `initial_value`). Everything under `card` is apexcharts-card, except `responsive`; without `series`, one is made per stored series. A series without `entity` is matched to stored data by `id`, else `name`.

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

## Updates

When a new version renames a key, stored charts are converted at the next start, with their comments kept, and YAML with the old key is still accepted. The file with the charts changes only when a chart is next saved; after that, an older Cronchart skips the converted charts.

## Phone and desktop

`card.responsive` has the syntax of [ApexCharts' `responsive`](https://apexcharts.com/docs/options/responsive/), but goes by the width of the card, not of the browser, and its `options` may hold any card key except `series`, `variables` and `type`. See the snapshot example. Lists are replaced, not merged. ApexCharts' own `apex_config.responsive` still works, by browser width.

For colours that fit light and dark themes use `var(--primary-text-color)`, `var(--secondary-text-color)` and `var(--primary-color)`, also in `fillColor` and `goals`.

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

Text categories, in a chart without `map` (records like `{day: Mon, amount: 3}`):

```yaml
card:
  series:
    - name: amount
      type: column
      data_generator: "return rows.map(r => ({x: r.day, y: r.amount}));"
  apex_config:
    xaxis: {type: category}
```

Add to `apex_config` for other shapes:

| Shape | Options |
|---|---|
| Horizontal bars | `chart: {type: bar}`, `plotOptions: {bar: {horizontal: true}}` |
| Heatmap, one series per row | `chart: {type: heatmap}`, `fill: {type: solid, opacity: 1}` |
| Treemap | `chart: {type: treemap}`; for names in the boxes `show: {datalabels: true}` on the series |
| Radar | `chart: {type: radar}` |

## Limits

Requests

- `cursor.format` is what is **sent** to the API. Values read from the response may be ISO text or epoch seconds or milliseconds whatever it is (numbers inside text only with `s` or `ms`).
- `path` is below the connection's URL, or a whole `http(s)://` URL. Query values go in `params`. Redirects are refused.
- No pagination: an API that returns newest first and truncates can leave gaps.
- Responses and `jq` output are capped at 10 MB; `jq` has 5 seconds and 256 MB.
- `align` uses UTC days. If the API's days follow another zone, set `lag: 1d`. Dates without a zone are read in Home Assistant's time zone.

Secrets

- Enter an API key in the connection form (headers, query parameters or basic auth), not in the chart YAML. It is added to every request below the connection's URL, never to a `path` that is a whole URL, even on the same host. `!secret` and templates are not supported.
- Do not put secrets in the base URL path; use headers, query parameters or basic auth.
- Secrets under 4 characters are not removed from output.
- Home Assistant stores credentials in plaintext, and they are visible while typed into the form.
- Chart YAML holds JavaScript that runs in every viewer's browser, so only admins can write it. Every logged-in user can read every chart.

Charts

- With dates: line, area, column, scatter, candlestick, range area, pie, donut, radial bar. Without `map`, with `xaxis: {type: category}`: columns, bars, heatmap, treemap, radar. Not timeline or Sankey.
- A category chart uses `chart.events.beforeMount` itself.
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

See a chart before saving it, at several card widths, without Home Assistant (needs `jq` and Playwright's Chromium; the theme is a stand-in):

```sh
.venv/bin/python tools/render.py chart.yaml --data response.json --width 360,500,1000 --theme dark,light -o /tmp/out
```

`response.json` is the API's response, or `{name: response}` with `requests`; `cronchart/preview` with `"full": true` returns it as `response`. The script exits with 1 on a JavaScript error or an empty chart. `--viewport 1600` tests a narrow card on a wide screen.
