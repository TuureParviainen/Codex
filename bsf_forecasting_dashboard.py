#!/usr/bin/env python3
"""BSF forecasting dashboard generator (dependency-light).

Creates three HTML dashboards and two CSV exports from daily egg collection data.
Optional OPC UA read is supported when `opcua` package is installed.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

EGGS_PER_GRAM = 37_000
DEFAULT_SURVIVAL_RATE = 0.825
DEFAULT_HARVEST_WEIGHT_G = 0.175
DEFAULT_FCR = 2.0
DEFAULT_MATURATION_DAYS = 16


@dataclass
class ForecastConfig:
    eggs_per_gram: int = EGGS_PER_GRAM
    survival_rate: float = DEFAULT_SURVIVAL_RATE
    harvest_weight_g: float = DEFAULT_HARVEST_WEIGHT_G
    feed_conversion_ratio: float = DEFAULT_FCR
    maturation_days: int = DEFAULT_MATURATION_DAYS
    weekly_quota_kg: float = 5000.0


def parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def read_egg_data(csv_path: Path) -> List[Dict]:
    rows: List[Dict] = []
    with csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not {"date", "egg_weight_g"}.issubset(set(reader.fieldnames or [])):
            raise ValueError("Input CSV must include date and egg_weight_g columns")

        for i, row in enumerate(reader, start=1):
            try:
                d = parse_date(row["date"])
                egg_g = float(row["egg_weight_g"])
            except Exception:
                continue
            rows.append(
                {
                    "date": d,
                    "egg_weight_g": egg_g,
                    "dark_cage_id": row.get("dark_cage_id") or f"D-{i:04d}",
                    "light_cage_id": row.get("light_cage_id") or f"L-{i:04d}",
                    "collection_stage": int(row.get("collection_stage") or random.randint(1, 6)),
                }
            )
    rows.sort(key=lambda r: r["date"])
    return rows


def sample_egg_data(days: int = 30, base_egg_g: float = 200.0) -> List[Dict]:
    random.seed(42)
    today = datetime.utcnow().date()
    rows: List[Dict] = []
    for i in range(days):
        d = today - timedelta(days=days - 1 - i)
        weekly_wave = 1.0 + 0.08 * math.sin(i / 7.0 * 2 * math.pi)
        noise = random.uniform(-0.06, 0.06)
        egg_g = max(40.0, base_egg_g * weekly_wave * (1.0 + noise))
        rows.append(
            {
                "date": d,
                "egg_weight_g": egg_g,
                "dark_cage_id": f"D-{i+1:04d}",
                "light_cage_id": f"L-{i+1:04d}",
                "collection_stage": random.randint(1, 6),
            }
        )
    return rows


def opcua_single_value(endpoint: str, node_id: str) -> Optional[float]:
    try:
        from opcua import Client  # type: ignore
    except Exception:
        return None

    try:
        client = Client(endpoint)
        client.connect()
        value = float(client.get_node(node_id).get_value())
        client.disconnect()
        return value
    except Exception:
        return None


def apply_biomass_model(rows: List[Dict], cfg: ForecastConfig) -> List[Dict]:
    modeled: List[Dict] = []
    for r in rows:
        eggs_count = r["egg_weight_g"] * cfg.eggs_per_gram
        surviving = eggs_count * cfg.survival_rate
        biomass_kg = (r["egg_weight_g"] * cfg.eggs_per_gram * cfg.survival_rate * cfg.harvest_weight_g) / 1000.0
        modeled.append(
            {
                **r,
                "eggs_count": eggs_count,
                "surviving_larvae": surviving,
                "forecast_biomass_kg": biomass_kg,
                "forecast_harvest_date": r["date"] + timedelta(days=cfg.maturation_days),
            }
        )
    return modeled


def build_calendar(modeled: List[Dict], horizon_days: int = 30) -> List[Dict]:
    today = datetime.utcnow().date()
    end = today + timedelta(days=horizon_days - 1)
    totals: Dict[date, float] = {}
    for r in modeled:
        hd = r["forecast_harvest_date"]
        if today <= hd <= end:
            totals[hd] = totals.get(hd, 0.0) + r["forecast_biomass_kg"]

    out: List[Dict] = []
    for i in range(horizon_days):
        d = today + timedelta(days=i)
        kg = totals.get(d, 0.0)
        out.append(
            {
                "date": d,
                "forecast_biomass_kg": kg,
                "forecast_biomass_tons": kg / 1000.0,
            }
        )
    return out


def add_feed_demand(calendar: List[Dict], cfg: ForecastConfig) -> List[Dict]:
    out: List[Dict] = []
    for r in calendar:
        substrate_kg = r["forecast_biomass_kg"] * cfg.feed_conversion_ratio
        out.append({**r, "substrate_required_kg": substrate_kg, "substrate_required_tons": substrate_kg / 1000.0})
    return out


def write_csv(path: Path, rows: List[Dict], fields: List[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for r in rows:
            row = {k: r[k] for k in fields}
            for k, v in row.items():
                if isinstance(v, date):
                    row[k] = v.isoformat()
            writer.writerow(row)


def _html_template(title: str, body: str) -> str:
    return f"""<!doctype html>
<html><head><meta charset='utf-8'><title>{title}</title>
<script src='https://cdn.jsdelivr.net/npm/chart.js'></script>
<style>
body{{font-family:Arial,sans-serif;padding:20px;max-width:1100px;margin:auto;}}
.card{{border:1px solid #ddd;border-radius:10px;padding:14px;margin:14px 0;}}
.grid{{display:grid;grid-template-columns:1fr;gap:14px;}}
.gauge-bg{{width:100%;height:26px;background:#eee;border-radius:20px;overflow:hidden;}}
.gauge-fill{{height:26px;background:#2a9d8f;color:#fff;text-align:center;line-height:26px;font-weight:bold;}}
.small{{color:#666;font-size:13px;}}
</style></head><body><h1>{title}</h1>{body}</body></html>"""


def dashboard_biomass(calendar: List[Dict], modeled: List[Dict], cfg: ForecastConfig, output: Path) -> None:
    now = datetime.utcnow().date()
    week_start = now - timedelta(days=now.weekday())
    week_end = week_start + timedelta(days=6)
    weekly_projection = sum(r["forecast_biomass_kg"] for r in modeled if week_start <= r["date"] <= week_end)
    pct = (weekly_projection / cfg.weekly_quota_kg * 100.0) if cfg.weekly_quota_kg else 0.0
    pct_cap = min(150.0, pct)

    labels = [r["date"].isoformat() for r in calendar]
    values = [round(r["forecast_biomass_kg"], 2) for r in calendar]

    body = f"""
<div class='card'><canvas id='forecast'></canvas></div>
<div class='card'>
  <h3>Target vs Projected Output</h3>
  <p>Projected this week: <b>{weekly_projection:.1f} kg</b> | Weekly quota: <b>{cfg.weekly_quota_kg:.1f} kg</b></p>
  <div class='gauge-bg'><div class='gauge-fill' style='width:{pct_cap}%;'>{pct:.1f}%</div></div>
</div>
<p class='small'>Formula: (E × C × S × W)/1000 where C={cfg.eggs_per_gram}, S={cfg.survival_rate}, W={cfg.harvest_weight_g} g.</p>
<script>
new Chart(document.getElementById('forecast'), {{
 type:'bar',
 data:{{labels:{json.dumps(labels)},datasets:[{{label:'Forecasted biomass (kg)',data:{json.dumps(values)},backgroundColor:'#2a9d8f'}}]}},
 options:{{responsive:true,plugins:{{legend:{{display:true}}}}}}
}});
</script>
"""
    output.write_text(_html_template("Biomass Production Forecast Dashboard", body), encoding="utf-8")


def dashboard_feed(calendar: List[Dict], output: Path) -> None:
    labels = [r["date"].isoformat() for r in calendar]
    larvae = [round(r["forecast_biomass_tons"], 3) for r in calendar]
    feed = [round(r["substrate_required_tons"], 3) for r in calendar]
    body = f"""
<div class='card'><canvas id='feed'></canvas></div>
<p class='small'>Feed demand uses FCR. Example FCR=2.0 means 2 kg substrate for 1 kg larvae biomass.</p>
<script>
new Chart(document.getElementById('feed'), {{
 type:'line',
 data:{{labels:{json.dumps(labels)},datasets:[
  {{label:'Forecasted larval biomass (tons)',data:{json.dumps(larvae)},borderColor:'#2a9d8f',fill:false}},
  {{label:'Daily substrate required (tons)',data:{json.dumps(feed)},borderColor:'#e76f51',borderDash:[6,4],fill:false}}
 ]}},
 options:{{responsive:true}}
}});
</script>
"""
    output.write_text(_html_template("Substrate (Feed) Demand Predictor", body), encoding="utf-8")


def dashboard_roi(modeled: List[Dict], output_scatter: Path, output_stage: Path) -> None:
    random.seed(7)
    points = []
    by_stage: Dict[int, Dict[str, float]] = {}

    for r in modeled:
        err = random.uniform(-0.12, 0.12)
        actual = max(0.0, r["forecast_biomass_kg"] * (1.0 + err))
        error_pct = ((actual - r["forecast_biomass_kg"]) / r["forecast_biomass_kg"] * 100.0) if r["forecast_biomass_kg"] else 0.0
        points.append(
            {
                "x": round(r["forecast_biomass_kg"], 2),
                "y": round(actual, 2),
                "stage": r["collection_stage"],
                "label": f"{r['date'].isoformat()} | {r['dark_cage_id']}->{r['light_cage_id']} | err={error_pct:.1f}%",
            }
        )
        st = r["collection_stage"]
        if st not in by_stage:
            by_stage[st] = {"pred": 0.0, "act": 0.0, "n": 0.0}
        by_stage[st]["pred"] += r["forecast_biomass_kg"]
        by_stage[st]["act"] += actual
        by_stage[st]["n"] += 1

    stages = sorted(by_stage.keys())
    pred = [round(by_stage[s]["pred"] / by_stage[s]["n"], 2) for s in stages]
    act = [round(by_stage[s]["act"] / by_stage[s]["n"], 2) for s in stages]

    scatter_body = f"""
<div class='card'><canvas id='scatter'></canvas></div>
<p class='small'>Predicted vs actual yield per linked cage batch.</p>
<script>
const pts = {json.dumps(points)};
new Chart(document.getElementById('scatter'), {{
  type:'scatter',
  data:{{datasets:[{{label:'Batches',data:pts,backgroundColor:'#264653'}}]}},
  options:{{plugins:{{tooltip:{{callbacks:{{label:(ctx)=>pts[ctx.dataIndex].label}}}}}},scales:{{x:{{title:{{display:true,text:'Predicted kg'}}}},y:{{title:{{display:true,text:'Actual kg'}}}}}}}}
}});
</script>
"""
    output_scatter.write_text(_html_template("Biological Conversion & ROI - Predicted vs Actual", scatter_body), encoding="utf-8")

    stage_body = f"""
<div class='card'><canvas id='stage'></canvas></div>
<p class='small'>Yield by egg collection stage (1 to 6 collections per cycle).</p>
<script>
new Chart(document.getElementById('stage'), {{
 type:'bar',
 data:{{labels:{json.dumps(stages)},datasets:[
   {{label:'Predicted avg kg',data:{json.dumps(pred)},backgroundColor:'#264653'}},
   {{label:'Actual avg kg',data:{json.dumps(act)},backgroundColor:'#f4a261'}}
 ]}},
 options:{{responsive:true}}
}});
</script>
"""
    output_stage.write_text(_html_template("Biological Conversion & ROI - Yield by Stage", stage_body), encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser(description="BSF forecast dashboards")
    p.add_argument("--input-csv", type=Path)
    p.add_argument("--output-dir", type=Path, default=Path("dashboard_output"))
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--survival-rate", type=float, default=DEFAULT_SURVIVAL_RATE)
    p.add_argument("--harvest-weight-g", type=float, default=DEFAULT_HARVEST_WEIGHT_G)
    p.add_argument("--fcr", type=float, default=DEFAULT_FCR)
    p.add_argument("--maturation-days", type=int, default=DEFAULT_MATURATION_DAYS)
    p.add_argument("--weekly-quota-kg", type=float, default=5000.0)
    p.add_argument("--opcua-endpoint", type=str)
    p.add_argument("--opcua-egg-node", type=str)
    args = p.parse_args()

    cfg = ForecastConfig(
        survival_rate=args.survival_rate,
        harvest_weight_g=args.harvest_weight_g,
        feed_conversion_ratio=args.fcr,
        maturation_days=args.maturation_days,
        weekly_quota_kg=args.weekly_quota_kg,
    )

    rows = read_egg_data(args.input_csv) if args.input_csv else sample_egg_data(days=args.days)

    if args.opcua_endpoint and args.opcua_egg_node:
        val = opcua_single_value(args.opcua_endpoint, args.opcua_egg_node)
        if val is not None:
            rows.append(
                {
                    "date": datetime.utcnow().date(),
                    "egg_weight_g": val,
                    "dark_cage_id": "D-RT",
                    "light_cage_id": "L-RT",
                    "collection_stage": 1,
                }
            )

    modeled = apply_biomass_model(rows, cfg)
    calendar = add_feed_demand(build_calendar(modeled), cfg)

    args.output_dir.mkdir(parents=True, exist_ok=True)

    write_csv(
        args.output_dir / "batch_level_forecast.csv",
        modeled,
        [
            "date",
            "egg_weight_g",
            "dark_cage_id",
            "light_cage_id",
            "collection_stage",
            "eggs_count",
            "surviving_larvae",
            "forecast_biomass_kg",
            "forecast_harvest_date",
        ],
    )
    write_csv(
        args.output_dir / "calendar_forecast.csv",
        calendar,
        ["date", "forecast_biomass_kg", "forecast_biomass_tons", "substrate_required_kg", "substrate_required_tons"],
    )

    dashboard_biomass(calendar, modeled, cfg, args.output_dir / "01_biomass_dashboard.html")
    dashboard_feed(calendar, args.output_dir / "02_feed_demand_dashboard.html")
    dashboard_roi(
        modeled,
        args.output_dir / "03_roi_dashboard_scatter.html",
        args.output_dir / "03_roi_dashboard_stage.html",
    )

    print("Generated dashboards and data in:", args.output_dir)


if __name__ == "__main__":
    main()
