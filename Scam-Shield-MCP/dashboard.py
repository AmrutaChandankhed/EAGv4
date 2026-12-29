"""
dashboard.py - the case dashboard, built with Prefab (Python components -> a web UI).

Three tabs:
  Latest case : risk gauge, verdict, evidence, and buttons to mark it reported or closed
  All cases   : a searchable, sortable table
  Insights    : charts of scams by brand and cases by verdict
"""

from collections import Counter

from prefab_ui.actions import Fetch, ShowToast
from prefab_ui.app import PrefabApp
from prefab_ui.components import (Alert, AlertDescription, AlertTitle, Badge, Button, Card, CardContent,
                                  CardHeader, CardTitle, Column, DataTable, DataTableColumn, Grid, Heading,
                                  Metric, Muted, Ring, Row, Tab, Tabs, Text)
from prefab_ui.components.charts import BarChart, ChartSeries, PieChart

VERDICT_STYLE = {"LIKELY SCAM": "destructive", "SUSPICIOUS": "secondary", "LOOKS SAFE": "default"}


def ring_variant(score: int) -> str:
    return "destructive" if score >= 60 else "warning" if score >= 30 else "success"


def status_button(label: str, case_id: str, status: str, ui_key: str, base_url: str, variant: str) -> None:
    Button(label, variant=variant, on_click=Fetch(
        url=f"{base_url}/api/cases/{case_id}/status",
        method="POST",
        headers={"Content-Type": "application/json", "X-UI-Key": ui_key},
        body={"status": status},
        on_success=ShowToast(f"{case_id} is now {status}. Reload to refresh the table.", variant="success"),
        on_error=ShowToast("Could not update: {{ $error }}", variant="error"),
    ))


def latest_case_tab(case: dict, ui_key: str, base_url: str) -> None:
    with Grid(columns=[1, 2], gap=4):
        with Card():
            with CardHeader():
                CardTitle("Risk score")
            with CardContent():
                with Column(gap=3, css_class="items-center"):
                    Ring(value=case["risk_score"], max=100, label=f"{case['risk_score']}/100",
                         variant=ring_variant(case["risk_score"]), size="lg")
                    Badge(case["verdict"], variant=VERDICT_STYLE.get(case["verdict"], "default"))
        with Card():
            with CardHeader():
                CardTitle(f"{case['id']}: {case['title']}")
            with CardContent():
                with Column(gap=2):
                    with Row(gap=2):
                        Badge(f"Status: {case['status']}", variant="outline")
                        Badge(f"Brand: {case['brand']}", variant="outline")
                        for domain in case["domains"]:
                            Badge(domain, variant="secondary")
                    for line in case["evidence"] or ["No evidence was saved."]:
                        Text(f"• {line}")
                    Muted(f"Created {case['created_at']}")
                    if ui_key:
                        with Row(gap=2):
                            status_button("Mark reported", case["id"], "reported", ui_key, base_url, "default")
                            status_button("Close case", case["id"], "closed", ui_key, base_url, "outline")
                    else:
                        Muted("Changing case status requires the analyst role.")


def build_dashboard(cases: list, ui_key: str, base_url: str) -> PrefabApp:
    high = [c for c in cases if c["risk_score"] >= 60]
    brands = Counter(c["brand"] for c in cases if c["brand"] != "None")
    verdicts = Counter(c["verdict"] for c in cases)

    with PrefabApp(title="Scam Shield - Cases") as app:
        with Column(gap=5):
            Heading("🛡️ Scam Shield case desk")
            with Grid(columns=4, gap=4):
                Metric(label="All cases", value=len(cases))
                Metric(label="Open", value=sum(c["status"] == "open" for c in cases))
                Metric(label="Reported", value=sum(c["status"] == "reported" for c in cases))
                Metric(label="High risk", value=len(high), description="score 60 or more")

            if not cases:
                with Alert():
                    AlertTitle("No cases yet")
                    AlertDescription("Ask the agent to check a message and save it as a case.")
                return app

            with Tabs(value="latest"):
                with Tab("Latest case", value="latest"):
                    latest_case_tab(cases[-1], ui_key, base_url)
                with Tab("All cases", value="all"):
                    DataTable(
                        columns=[DataTableColumn(key="id", header="ID", sortable=True),
                                 DataTableColumn(key="title", header="Title"),
                                 DataTableColumn(key="verdict", header="Verdict", sortable=True),
                                 DataTableColumn(key="risk_score", header="Risk", sortable=True, align="right"),
                                 DataTableColumn(key="brand", header="Brand", sortable=True),
                                 DataTableColumn(key="status", header="Status", sortable=True)],
                        rows=[{k: c[k] for k in ("id", "title", "verdict", "risk_score", "brand", "status")}
                              for c in reversed(cases)],
                        search=True, paginated=True, page_size=10)
                with Tab("Insights", value="insights"):
                    with Grid(columns=2, gap=4):
                        with Card():
                            with CardHeader():
                                CardTitle("Brands imitated")
                            with CardContent():
                                if brands:
                                    BarChart(data=[{"brand": b, "cases": n} for b, n in brands.most_common(8)],
                                             series=[ChartSeries(data_key="cases", label="Cases")], x_axis="brand")
                                else:
                                    Muted("No brand was imitated yet.")
                        with Card():
                            with CardHeader():
                                CardTitle("Verdicts")
                            with CardContent():
                                PieChart(data=[{"verdict": v, "cases": n} for v, n in verdicts.items()],
                                         data_key="cases", name_key="verdict", show_legend=True)
            Muted("Deleting a case is only possible through the agent, as an analyst, after you approve it.")
    return app
