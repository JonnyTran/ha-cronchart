<div align="center">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/custom_components/cronchart/brand/icon.png" alt="Cronchart icon" width="128">

  # Cronchart

  <em>Turn any HTTP API into a live Home Assistant chart.</em>

  <a href="https://github.com/JonnyTran/ha-cronchart/releases"><img src="https://img.shields.io/github/v/release/JonnyTran/ha-cronchart" alt="Release"></a>
  <a href="https://github.com/JonnyTran/ha-cronchart/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/JonnyTran/ha-cronchart/validate.yml?branch=main&label=tests" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/JonnyTran/ha-cronchart" alt="License"></a>
</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/usage-800-dark.gif">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/usage-800-light.gif" alt="Heatmap of power use, weekdays by hour, always the last 7 days: as the last updated time advances, new hours replace those of last week and the title follows the new peak" width="100%">
</picture>

| Why Cronchart | |
|---|---|
| **Little work** | Describe the chart to your AI assistant. It previews real data through [ha_mcp](https://github.com/homeassistant-ai/ha-mcp), then saves the chart. |
| **Stays current** | Refreshes on your schedule and catches up after a restart. Open dashboards follow. |
| **Lightweight** | Can ask the API only for what is new. Stores only what the chart draws. |
| **Flexible** | Join several APIs, and Home Assistant's own sensor statistics, in one chart and reshape the data with `jq`. |

[Get started](#get-started) · [Gallery](#gallery) · [Secrets and privacy](#secrets-and-privacy) · [Reference](#reference)

## Get started

### 1. Install

[![Open Cronchart in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=JonnyTran&repository=ha-cronchart&category=integration)

Built and tested for Home Assistant 2026.12.

1. Use the button, or **Settings > Marketplace > Add from link**: `https://github.com/JonnyTran/ha-cronchart`, type **Integration** (needs a GitHub connection). With HACS: **Custom repositories**, category **Integration**.
2. Install **Cronchart** and **apexcharts-card** (a Dashboard item).
3. Restart Home Assistant, then reload the browser page.

### 2. Connect your API

**Settings > Devices & services > Add integration > Cronchart**: enter a name, the base URL and the credentials. One connection per API.

To try it without an API key, use the name `earthquakes` and the URL `https://earthquake.usgs.gov`.

### 3. Create a chart

**Ask your assistant**, with ha_mcp connected. It gets the chart format from Home Assistant. Example prompt:

```text
Using ha_mcp and my Cronchart connection "earthquakes", chart earthquakes above 5.5 of the
last 14 days. Preview it first and show me the records, then create the chart and add the
card to my dashboard.
```

| Then say | What happens |
|---|---|
| *"Only label the strongest one"* | Updates the YAML; open dashboards follow |
| *"Make it fit my phone"* | Adds a layout for narrow cards |
| *"Why is my chart empty?"* | Runs the preview and reads the error or the records |

**Or write YAML:** on the connection, **Configure > New chart**. **Edit a chart** is in the same place.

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

A chart uses the connection with its own name. For any other, add `connection: <its name>`; a connection named `My API` is `connection: my_api`.

<details>
<summary>Example: POST request, daily candles</summary>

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

</details>

<details>
<summary>Example: several requests in one chart, spending against budget</summary>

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
    tooltip: {x: {formatter: "[[[ return v => v ]]]"}, y: {formatter: "[[[ return v => '$' + v ]]]"}}
  responsive:
    - breakpoint: 480                  # while the card is narrower than 480 pixels
      options:
        apex_config:
          yaxis: {labels: {minWidth: 120, maxWidth: 150, style: {fontSize: 11px}}}
```

</details>

<details>
<summary>Example: a Home Assistant sensor, heatmap by hour of the week</summary>

`statistics` reads a sensor's long-term statistics from Home Assistant instead of an API: no URL or token. The chart still names a connection, any one; it is not contacted. The sensor needs a `state_class`. The response is a list of rows like `{"id": "sensor.power", "start": "2026-12-01T14:00:00-08:00", "mean": 412.5, "min": 80, "max": 1900}`, with `start` in Home Assistant's time zone. `keep` is the range that is read.

<!-- example:statistics -->
```yaml
chart: power_by_hour
connection: earthquakes              # any connection; it is not contacted
statistics: sensor.power             # one id or a list
period: hour
keep: 8w
cron: "20 * * * *"
jq: |
  map(select(.mean != null)
    | {day: (.start[:10] | strptime("%Y-%m-%d") | mktime | strftime("%a")), hour: (.start[11:13] | tonumber), mean})
  | group_by([.day, .hour])
  | map({day: .[0].day, hour: .[0].hour, value: (map(.mean) | add / length)})
card:
  header:
    show: true
    title: |
      [[[ const top = [...variables.records].sort((a, b) => b.value - a.value)[0];
          return top ? `Most power is used on ${top.day} at ${top.hour}:00` : 'Power by hour of the week'; ]]]
  modern_tooltip: {enabled: false}
  all_series_config: {show: {in_header: false}}
  series:
    - name: Sun
      data_generator: "return rows.filter(r => r.day === 'Sun').map(r => ({x: String(r.hour), y: r.value}));"
    - name: Sat
      data_generator: "return rows.filter(r => r.day === 'Sat').map(r => ({x: String(r.hour), y: r.value}));"
    - name: Fri
      data_generator: "return rows.filter(r => r.day === 'Fri').map(r => ({x: String(r.hour), y: r.value}));"
    - name: Thu
      data_generator: "return rows.filter(r => r.day === 'Thu').map(r => ({x: String(r.hour), y: r.value}));"
    - name: Wed
      data_generator: "return rows.filter(r => r.day === 'Wed').map(r => ({x: String(r.hour), y: r.value}));"
    - name: Tue
      data_generator: "return rows.filter(r => r.day === 'Tue').map(r => ({x: String(r.hour), y: r.value}));"
    - name: Mon
      data_generator: "return rows.filter(r => r.day === 'Mon').map(r => ({x: String(r.hour), y: r.value}));"
  apex_config:
    chart: {type: heatmap, height: 250}
    subtitle: {text: "Average W, last 8 weeks. Stronger orange: more.", offsetY: 4, style: {fontSize: 12px, color: var(--secondary-text-color)}}
    fill: {type: solid, opacity: 1}
    stroke: {width: 2, colors: [var(--card-background-color)]}
    legend: {show: false}
    dataLabels: {enabled: false}
    grid: {show: false, padding: {top: -20}}
    plotOptions:
      heatmap:
        radius: 2
        enableShades: false
        colorScale:
          ranges:
            - {from: 0, to: 200, color: "#7d8fa333"}
            - {from: 200, to: 500, color: "#f08c0040"}
            - {from: 500, to: 1000, color: "#f08c0080"}
            - {from: 1000, to: 100000, color: "#f08c00"}
    xaxis:
      type: category
      axisBorder: {show: false}
      axisTicks: {show: false}
      labels: {rotate: 0, formatter: "[[[ return v => v % 6 ? '' : v + ':00' ]]]"}
    tooltip:
      x: {formatter: "[[[ return v => v + ':00' ]]]"}
      y: {formatter: "[[[ return v => Math.round(v) + ' W' ]]]"}
```

</details>

### 4. Add the card

```yaml
type: custom:cronchart-card
chart: earthquakes
```

## Gallery

Earthquakes are real data from USGS, the rest is made up. Paths such as `/usage` stand for your own API.

<table>
<tr>
<td width="50%" valign="top">

**Spending against normal and budget**<br>Two requests joined. Dot: normal by today. Line: budget.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/spending-440-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/spending-440-light.png" alt="Bars of spending per category with marks for normal and budget" width="380">
</picture>

<details>
<summary>YAML</summary>

The responses have the shape of the [Sure](https://github.com/we-promise/sure) finance app's API; for Sure, put `/api/v1` before both paths.

<!-- example:gallery_spending -->
```yaml
chart: spending
connection: my_budget
cron: "15 */3 * * *"
requests:
  spending: {path: /spending_vs_normal}
  budget: {path: /budget_categories, params: {per_page: 100}}
# One row per category and subcategory with spending; a subcategory under 10 in both spent and normal is left out.
jq: |
  # the budget list is newest month first and has no dates: take the first budget
  .budget.budget_categories as $all
  | ($all | map(select(.budget_id == $all[0].budget_id and .budgeted_spending_cents > 0)
      | {(.category.id): (.budgeted_spending_cents / 100)}) | add // {}) as $budget
  | def row($parent): {
      name: (if .direct then "other" else .name end),
      spent: (.total | tonumber),
      normal: (.normal // 0 | tonumber),
      budget: (if .direct or .id == null then null else $budget[.id] end),
      parent: $parent
    };
  .spending.categories
  | map(row(true), (select(.id) | .subcategories[] | row(false)))
  | map(select((.spent | round) > 0 and (.parent or ([.spent, .normal] | max) >= 10)))
variables:
  total: $.spending.total
  normal: $.spending.normal_total
card:
  header:
    show: true
    title: |
      [[[ const f = v => '$' + Math.round(Math.abs(v)).toLocaleString();
          if (variables.normal == null) return `Spent ${f(variables.total)} this month`;
          const d = variables.total - variables.normal, gap = r => (r.spent - r.normal) * Math.sign(d);
          const top = variables.records.filter(r => r.parent).sort((a, b) => gap(b) - gap(a))[0];
          return `${f(d)} ${d < 0 ? 'below' : 'above'} normal` + (top && gap(top) > 0 ? `, led by ${top.name}` : ''); ]]]
  modern_tooltip: {enabled: false}
  series:
    - name: spent
      type: column
      show: {in_header: false, datalabels: true}
      data_generator: |
        const mark = (name, value, style) => value ? [{name, value, strokeColor: 'var(--primary-text-color)', ...style}] : [];
        return rows.map(r => ({
          x: (r.parent ? '' : '\u2003') + r.name,
          y: r.spent,
          fillColor: r.spent - r.normal >= 25 ? (r.parent ? '#f08c00' : '#f08c0099') : (r.parent ? '#7d8fa3' : '#7d8fa388'),
          goals: [
            ...mark('normal by today', r.normal, {strokeWidth: 6, strokeHeight: 0, strokeLineCap: 'round'}),
            ...mark('budget, full month', r.budget, {strokeWidth: 1.5, strokeHeight: 7}),
          ],
        }));
  apex_config:
    chart:
      type: bar
      height: "[[[ return variables.records.length * 22 + 48 ]]]"
    subtitle:
      text: "[[[ return `$${Math.round(variables.total).toLocaleString()} spent this month  ·  ● normal by today  ·  | full-month budget  ·  orange: $25 or more above normal` ]]]"
      offsetY: 4
      style: {fontSize: 12px, color: var(--secondary-text-color)}
    plotOptions: {bar: {horizontal: true, barHeight: 50%, borderRadius: 0, dataLabels: {position: top}}}
    grid: {show: false, padding: {top: -20, bottom: -10, left: -6, right: 12}}
    legend: {show: false}
    dataLabels:
      enabled: true
      textAnchor: start
      offsetX: 9999   # stopped at the right edge: a column of amounts
      formatter: "[[[ return (v, {dataPointIndex: i}) => { const r = variables.records[i], d = Math.round(r.spent - r.normal); return (d >= 25 ? `+${d.toLocaleString()}\u2002` : '') + '$' + Math.round(v).toLocaleString(); } ]]]"
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
    xaxis:
      type: category
      labels: {show: false}
      axisBorder: {show: false}
      axisTicks: {show: false}
    yaxis:
      max: "[[[ return 1.2 * Math.max(1, ...variables.records.map(r => Math.max(r.spent, r.normal, r.budget))) ]]]"
      labels:
        align: left
        minWidth: 205
        maxWidth: 240
        offsetX: -12
        offsetY: 3
        style:
          fontSize: 12px
          colors: "[[[ return variables.records.map(r => r.parent ? 'var(--primary-text-color)' : 'var(--secondary-text-color)') ]]]"
    tooltip:
      x: {formatter: "[[[ return v => v ]]]"}   # the card reads it as a date otherwise
      y: {formatter: "[[[ return v => '$' + Math.round(v).toLocaleString() ]]]"}
  responsive:
    - breakpoint: 480
      options:
        header:
          title: |
            [[[ const d = Math.round(variables.total - variables.normal);
                return variables.normal == null ? 'Spent this month' : `$${Math.abs(d).toLocaleString()} ${d < 0 ? 'below' : 'above'} normal`; ]]]
        apex_config:
          subtitle: {text: "[[[ return `$${Math.round(variables.total).toLocaleString()} spent · ● normal by today · | budget` ]]]"}
          yaxis: {max: "[[[ return 1.95 * Math.max(1, ...variables.records.map(r => Math.max(r.spent, r.normal, r.budget))) ]]]", labels: {offsetX: -4, minWidth: 124, maxWidth: 124, style: {fontSize: 11px}}}
```

</details>

</td>
<td width="50%" valign="top">

**What changed most**<br>The same data, sorted by the difference from normal.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/difference-440-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/difference-440-light.png" alt="Bars left and right of zero: spending above and below normal per category" width="380">
</picture>

<details>
<summary>YAML</summary>

<!-- example:gallery_difference -->
```yaml
chart: spending_difference
connection: my_budget
cron: "15 */3 * * *"
requests:
  spending: {path: /spending_vs_normal}
  budget: {path: /budget_categories, params: {per_page: 100}}
# One row per category and subcategory with spending; a subcategory under 10 in both spent and normal is left out.
jq: |
  # the budget list is newest month first and has no dates: take the first budget
  .budget.budget_categories as $all
  | ($all | map(select(.budget_id == $all[0].budget_id and .budgeted_spending_cents > 0)
      | {(.category.id): (.budgeted_spending_cents / 100)}) | add // {}) as $budget
  | def row($parent): {
      name: (if .direct then "other" else .name end),
      spent: (.total | tonumber),
      normal: (.normal // 0 | tonumber),
      budget: (if .direct or .id == null then null else $budget[.id] end),
      parent: $parent
    };
  .spending.categories
  | map(row(true), (select(.id) | .subcategories[] | row(false)))
  | map(select((.spent | round) > 0 and (.parent or ([.spent, .normal] | max) >= 10)))
  | . as $r | [range(length) | select(($r[.].parent | not) or ($r[. + 1].parent != false)) | $r[.]]
  | map(select((.spent - .normal | fabs) >= 5)) | sort_by(.normal - .spent)
variables:
  total: $.spending.total
  normal: $.spending.normal_total
card:
  header:
    show: true
    title: |
      [[[ const f = v => '$' + Math.round(Math.abs(v)).toLocaleString();
          if (variables.normal == null) return `Spent ${f(variables.total)} this month`;
          const d = variables.total - variables.normal, gap = r => (r.spent - r.normal) * Math.sign(d);
          const top = [...variables.records].sort((a, b) => gap(b) - gap(a))[0];
          return `${f(d)} ${d < 0 ? 'below' : 'above'} normal` + (top && gap(top) > 0 ? `, led by ${top.name}` : ''); ]]]
  modern_tooltip: {enabled: false}
  series:
    - name: difference
      type: column
      show: {in_header: false, datalabels: true}
      data_generator: |
        return rows.map(r => ({x: r.name, y: r.spent - r.normal, fillColor: r.spent > r.normal ? '#f08c00' : '#7d8fa3'}));
  apex_config:
    chart: {type: bar, height: "[[[ return variables.records.length * 22 + 48 ]]]"}
    subtitle: {text: "Spent minus normal by today, this month", offsetY: 4, style: {fontSize: 12px, color: var(--secondary-text-color)}}
    plotOptions: {bar: {horizontal: true, barHeight: 55%, borderRadius: 0, dataLabels: {position: top}}}
    grid: {show: false, padding: {top: -20, bottom: -10, left: -6, right: 40}}
    legend: {show: false}
    dataLabels:
      enabled: true
      textAnchor: start
      offsetX: 6
      formatter: "[[[ return v => (v > 0 ? '+' : '-') + '$' + Math.abs(Math.round(v)) ]]]"
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
    tooltip:
      x: {formatter: "[[[ return v => v ]]]"}   # the card reads it as a date otherwise
      y: {formatter: "[[[ return v => (v > 0 ? '+' : '-') + '$' + Math.abs(Math.round(v)) ]]]"}
    xaxis: {type: category, labels: {show: false}, axisBorder: {show: false}, axisTicks: {show: false}}
    yaxis: {min: "[[[ return 1.8 * Math.min(-1, ...variables.records.map(r => r.spent - r.normal)) ]]]", max: "[[[ return 1.5 * Math.max(1, ...variables.records.map(r => r.spent - r.normal)) ]]]", labels: {align: left, minWidth: 120, maxWidth: 200, offsetY: 3, style: {fontSize: 12px, colors: var(--primary-text-color)}}}
  responsive:
    - breakpoint: 480
      options:
        apex_config:
          yaxis:
            max: "[[[ return 2.2 * Math.max(1, ...variables.records.map(r => r.spent - r.normal)) ]]]"
            min: "[[[ return 6 * Math.min(-1, ...variables.records.map(r => r.spent - r.normal)) ]]]"
```

</details>

</td>
</tr>
<tr>
<td width="50%" valign="top">

**Earthquakes, last 14 days**<br>History that grows with every fetch.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/earthquakes-440-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/earthquakes-440-light.png" alt="Scatter chart of earthquakes by day and magnitude, the strongest one labelled" width="380">
</picture>

<details>
<summary>YAML</summary>

<!-- example:gallery_earthquakes -->
```yaml
chart: earthquakes
path: /fdsnws/event/1/query
params: {format: geojson, minmagnitude: 5.5, starttime: "{{ cursor }}"}
cron: "*/15 * * * *"
cursor:
  select: $.features[*].properties.time
  format: iso
  lag: 1h
select: $.features[*].properties
map: {x: time, y: {magnitude: mag}, label: place}
card:
  chart_type: scatter
  graph_span: 14d
  header: {show: true, title: "Earthquakes, magnitude 5.5 and up"}
  all_series_config: {extend_to: false}   # no dot at "now"
  series:
    - name: magnitude
      show: {in_header: false, datalabels: true}
      # named: the strongest one, and any of 6.5 and up
      data_generator: |
        const top = rows.reduce((a, r) => r[1] >= a[1] ? r : a, [0, 0]);
        return rows.map(([x, y, more]) => {
          const named = x === top[0] || y >= 6.5;
          return {x, y, place: more?.label, near: more?.label?.replace(/^\d+ km \w+ of /, ''), named, fillColor: named ? '#f08c00' : '#7d8fa3'};
        });
  apex_config:
    chart: {height: 260}
    markers: {size: 6, strokeWidth: 0}
    grid: {borderColor: var(--divider-color), padding: {right: 16}}
    legend: {show: false}
    dataLabels:
      enabled: true
      offsetY: -8
      # keeps the text of a point near an edge inside the chart
      offsetX: |
        EVAL:({seriesIndex: s, dataPointIndex: i, w}) => {
          const p = w.config.series[s].data[i], g = w.globals, half = 3.6 * `${p?.y} ${p?.near}`.length;
          const at = g.gridWidth * (p?.x - g.minX) / (g.maxX - g.minX);
          return (Math.max(half - at, 0) - Math.max(at + half - g.gridWidth, 0)) / 2;   // ApexCharts adds it twice
        }
      background: {enabled: false}
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
      formatter: |
        EVAL:(v, {seriesIndex: s, dataPointIndex: i, w}) => {
          const p = w.config.series[s].data[i];
          return p?.named ? `${p.y.toFixed(1)} ${p.near ?? ''}` : '';
        }
    tooltip:
      y:
        formatter: |
          EVAL:(v, {seriesIndex: s, dataPointIndex: i, w}) => `${v} ${w.config.series[s].data[i]?.place ?? ''}`
    yaxis: {min: 5.5, decimalsInFloat: 1, tickAmount: 4}
```

</details>

</td>
<td width="50%" valign="top">

**Energy use, last 24 hours**<br>A Home Assistant energy sensor, no API. The peak stands out.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/energy-440-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/energy-440-light.png" alt="Columns of energy use per hour, the peak orange and labelled" width="380">
</picture>

<details>
<summary>YAML</summary>

<!-- example:gallery_energy -->
```yaml
chart: energy
connection: earthquakes              # any connection; it is not contacted
statistics: sensor.home_energy       # an energy sensor in kWh, as in the Energy dashboard
period: hour
cron: "15 * * * *"
map: {x: start, y: {energy: change}}   # change: what was added in that hour
variables: {kwh: "$[*].change"}
card:
  graph_span: 24h
  header:
    show: true
    title: "[[[ const k = variables.kwh ?? []; return k.length ? `${k.reduce((a, b) => a + b, 0).toFixed(1)} kWh used in 24 hours` : 'Energy use per hour' ]]]"
  series:
    - name: energy
      type: column
      show: {in_header: false, datalabels: true}
      data_generator: |
        const high = Math.max(...rows.map(r => r[1]));
        return rows.map(([x, y]) => ({x, y, named: y === high, fillColor: y === high ? '#f08c00' : '#7d8fa388'}));
  apex_config:
    chart: {height: 220}
    subtitle: {text: "kWh per hour. Orange: the peak.", offsetY: 4, style: {fontSize: 12px, color: var(--secondary-text-color)}}
    plotOptions: {bar: {columnWidth: 80%, borderRadius: 2, dataLabels: {position: top}}}
    grid: {show: false}
    legend: {show: false}
    dataLabels:
      offsetY: -12
      background: {enabled: false}
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
      formatter: "EVAL:(v, {seriesIndex: s, dataPointIndex: i, w}) => w.config.series[s].data[i]?.named ? v.toFixed(1) : ''"
    yaxis: {show: false, min: 0}
    xaxis: {labels: {format: "HH:mm"}, axisBorder: {show: false}, axisTicks: {show: false}}
    tooltip: {y: {formatter: "EVAL:v => v?.toFixed(2) + ' kWh'"}}
```

</details>

</td>
</tr>
</table>

<details>
<summary>YAML of the heatmap at the top</summary>

Response: `{"updated": "Tue 14:00", "usage": [{"day": "Mon", "hour": 0, "kwh": 0.3}, ...]}`, always the last 7 days.

<!-- example:gallery_usage -->
```yaml
chart: usage
path: /usage
cron: "5 * * * *"
select: $.usage[*]
variables: {updated: $.updated}
card:
  header:
    show: true
    title: |
      [[[ const top = [...variables.records].sort((a, b) => b.kwh - a.kwh)[0];
          return top ? `Most power is used on ${top.day} at ${top.hour}:00` : 'Power use by hour'; ]]]
  modern_tooltip: {enabled: false}
  series:
    - name: Sun
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Sun').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Sat
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Sat').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Fri
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Fri').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Thu
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Thu').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Wed
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Wed').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Tue
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Tue').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Mon
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Mon').map(r => ({x: String(r.hour), y: r.kwh}));"
  apex_config:
    chart: {type: heatmap, height: 250}
    subtitle: {text: "[[[ return `kWh per hour, last 7 days. Last updated ${variables.updated}` ]]]", offsetY: 4, style: {fontSize: 12px, color: var(--secondary-text-color)}}
    fill: {type: solid, opacity: 1}
    stroke: {width: 2, colors: [var(--card-background-color)]}
    legend: {show: false}
    dataLabels: {enabled: false}
    grid: {show: false, padding: {top: -20}}
    plotOptions:
      heatmap:
        radius: 2
        enableShades: false
        colorScale:
          ranges:
            - {from: 0, to: 0.4, color: "#7d8fa333"}
            - {from: 0.4, to: 0.8, color: "#f08c0040"}
            - {from: 0.8, to: 1.4, color: "#f08c0080"}
            - {from: 1.4, to: 9, color: "#f08c00"}
    xaxis:
      type: category
      axisBorder: {show: false}
      axisTicks: {show: false}
      labels: {rotate: 0, formatter: "[[[ return v => v % 6 ? '' : v + ':00' ]]]"}
    tooltip: {x: {formatter: "[[[ return v => v ]]]"}}
```

</details>

## Secrets and privacy

- Enter an API key in the connection form (headers, query parameters or basic auth), not in the chart YAML. It is added to every request below the connection's URL, never to a `path` that is a whole URL, even on the same host. `!secret` and templates are not supported.
- Do not put secrets in the base URL path; use headers, query parameters or basic auth.
- Secrets under 4 characters are not removed from output.
- Home Assistant stores credentials in plaintext, and they are visible while typed into the form.
- Chart YAML holds JavaScript that runs in every viewer's browser, so only admins can write it. Every logged-in user can read every chart.

## Reference

<details>
<summary>Chart keys</summary>

| Key | Meaning |
|---|---|
| `select` | JSONPath of the records. Optional |
| `jq` | Reshapes the list from `select`, or the whole response without `select`. Optional |
| `map` | Turns records into dated points that are kept as history. Without it, only the newest records are kept |
| `variables` | Values from the response, for use in card templates |
| `requests` | Several requests in one chart, see the example above |
| `statistics` | Instead of `path`: one or more Home Assistant sensor ids, whose long-term statistics are read for the range `keep`. Needs no URL or token; the chart's connection is not contacted |
| `period` | With `statistics`: `5minute`, `hour` (default), `day`, `week`, `month` or `year` |
| `cursor` | Asks only for data newer than the last fetch. `format`: `iso`, `date`, `s`, `ms` or `raw` (needs `initial_value`) |
| `{{ cursor }}`, `{{ now }}` | Work in `params` and `payload`, at any depth |
| `headers` | Extra headers, not for secrets |
| `timeout` | Seconds, default 10 |
| `keep` | How long rows are stored, when the card's range does not say |
| `card` | apexcharts-card options, plus `responsive`. Without `series`, one is made per stored series. A series without `entity` is matched to stored data by `id`, else `name` |

</details>

<details>
<summary>Design tips</summary>

The [gallery](#gallery) YAML has working code for each.

| Tip | How |
|---|---|
| Let the title state the finding | A template over `variables.records`; it is empty before the first fetch |
| Grey for normal, one colour for what matters | `fillColor` per point in `data_generator` |
| Label only the points that matter | `dataLabels.formatter` returns `''` for the others; the series needs `show: {datalabels: true}` |
| Explain marks in the subtitle, not a legend | `subtitle`, `legend: {show: false}` |
| Compare in place | `goals` draws a dot or a line on each bar |
| Remove what is not data | No grid, axis lines or ticks when values are labelled |
| Let the height follow the rows | `height: "[[[ return variables.records.length * 22 + 48 ]]]"` |
| Keep names readable in the tooltip of a category chart | `modern_tooltip: {enabled: false}` and `tooltip: {x: {formatter: "[[[ return v => v ]]]"}}`; `x: {show: false}` breaks the tooltip |

</details>

<details>
<summary>Phone and desktop, light and dark</summary>

`card.responsive` has the syntax of [ApexCharts' `responsive`](https://apexcharts.com/docs/options/responsive/), but goes by the width of the card, not of the browser, and its `options` may hold any card key except `series`, `variables` and `type`. See the spending chart in the gallery. Lists are replaced, not merged. ApexCharts' own `apex_config.responsive` still works, by browser width.

For colours that fit light and dark themes use `var(--primary-text-color)`, `var(--secondary-text-color)` and `var(--primary-color)`, also in `fillColor` and `goals`.

</details>

<details>
<summary>Label recipes and other shapes</summary>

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

</details>

<details>
<summary>ha_mcp commands</summary>

Admin only. `entry_id` is any cronchart connection. `ha_get_integration(entry_id, include_ws_commands=True)` returns the chart format and the steps.

```text
ha_set_integration(entry_id, ws_command="cronchart/preview",       ws_data={"yaml": "..."})   # runs once, saves nothing
ha_set_integration(entry_id, ws_command="cronchart/charts/create", ws_data={"yaml": "..."})
ha_set_integration(entry_id, ws_command="cronchart/charts/list")
ha_set_integration(entry_id, ws_command="cronchart/charts/update", ws_data={"chart_id": "earthquakes", "yaml": "..."})
ha_set_integration(entry_id, ws_command="cronchart/charts/delete", ws_data={"chart_id": "earthquakes"})
```

</details>

<details>
<summary>Limits</summary>

**Requests**

- `cursor.format` is what is **sent** to the API. Values read from the response may be ISO text or epoch seconds or milliseconds whatever it is (numbers inside text only with `s` or `ms`).
- `path` is below the connection's URL, or a whole `http(s)://` URL. Query values go in `params`. Redirects are refused.
- No pagination: an API that returns newest first and truncates can leave gaps.
- Responses and `jq` output are capped at 10 MB; `jq` has 5 seconds and 256 MB.
- `align` uses UTC days. If the API's days follow another zone, set `lag: 1d`. Dates without a zone are read in Home Assistant's time zone.

**Statistics**

- The sensor needs a `state_class`, or Home Assistant keeps no statistics for it.
- `5minute` only reaches back as far as the recorder keeps short-term statistics, about 10 days.
- The range read is always `keep`. A chart still needs a connection, which is not contacted.

**Charts**

- With dates: line, area, column, scatter, candlestick, range area, pie, donut, radial bar. Without `map`, with `xaxis: {type: category}`: columns, bars, heatmap, treemap, radar. Not timeline or Sankey.
- A category chart uses `chart.events.beforeMount` itself.
- Pie, donut and radial bar show the last point of each series.
- `transform` is ignored by apexcharts for this data and is rejected; use `data_generator` with `rows`.
- Shortening `graph_span` deletes older rows at the next fetch. `keep` prevents it.
- `range_selector`, `compare`, `energy_date_selection` and `sync` have no fixed range, so they need `keep`.
- Renamed series stay until they age out. Delete and recreate the chart to clear them.
- A chart cannot be renamed: delete it and create it again.
- After renaming a chart's sensor entity, reload open dashboards.
- With `map`, open cards redraw after every fetch. `card: {update_interval: 1min}` redraws at that pace instead, and only while the chart is on the screen. Without `map`, new data always redraws.
- The recorder stores the time of each fetch, without the sensor's attributes. To store nothing, add this to `configuration.yaml`: `recorder: {exclude: {entity_globs: ["sensor.cronchart_*"]}}`.

</details>

<details>
<summary>Updates</summary>

When a new version renames a key, stored charts are converted at the next start, with their comments kept, and YAML with the old key is still accepted. The file with the charts changes only when a chart is next saved; after that, an older Cronchart skips the converted charts.

</details>

<details>
<summary>Uninstall</summary>

1. Delete every chart (ask your assistant, or `cronchart/charts/delete`), then every connection.
2. Remove Cronchart in the Marketplace or HACS and restart.
3. Delete `/config/cronchart.db` and `/config/.storage/cronchart.charts`.

</details>

## Development

<details>
<summary>Test, render a chart, release</summary>

```sh
uv venv --python 3.14 && uv pip install --group dev
.venv/bin/pytest
```

See a chart before saving it, at several card widths, without Home Assistant (needs `jq` and Playwright's Chromium; the theme is a stand-in):

```sh
.venv/bin/python tools/render.py chart.yaml --data response.json --width 360,500,1000 --theme dark,light -o /tmp/out
```

`response.json` is the API's response (with `statistics`, the list of rows), or `{name: response}` with `requests`; `cronchart/preview` with `"full": true` returns it as `response`. The script exits with 1 on a JavaScript error or an empty chart. `--viewport 1600` tests a narrow card on a wide screen.

To release, raise `version` in `custom_components/cronchart/manifest.json`. After the merge to `main`, and once the checks pass, CI creates the tag and the GitHub release `v<version>`.

</details>
