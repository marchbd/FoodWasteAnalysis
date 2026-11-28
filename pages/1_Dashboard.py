import json
import re
import unicodedata
from urllib.request import urlopen

import pandas as pd
import plotly.express as px
import streamlit as st

from utils.data_loader import load_dataset
from utils.theme import apply_theme
from utils.navigation import render_top_nav

apply_theme()
render_top_nav("dashboard")

st.title("Food Waste Analytics")
st.caption("Explore wastage patterns across locations, commodities and time.")

data = load_dataset()
if data is None:
    st.error("Dataset missing. Add data/raw/Datasetfood.csv.")
    st.stop()

required = {
    "state", "district", "block", "month", "commodity", "distributed_stock_kg",
    "wastage_kg", "wastage_percent", "damaged_stock_kg", "risk_level",
    "storage_capacity_kg", "opening_stock_kg", "received_stock_kg",
    "delivery_delay_days",
}
missing = sorted(required - set(data.columns))
if missing:
    st.error(f"The dataset is missing columns required for analytics: {', '.join(missing)}")
    st.stop()

data = data.copy()
data["month_date"] = pd.to_datetime(data["month"], format="%Y-%m", errors="coerce")
for col in ["distributed_stock_kg", "wastage_kg", "wastage_percent", "damaged_stock_kg",
            "storage_capacity_kg", "opening_stock_kg", "received_stock_kg", "delivery_delay_days"]:
    data[col] = pd.to_numeric(data[col], errors="coerce")
data = data.dropna(subset=["month_date", "wastage_kg", "wastage_percent"])
data["risk_level"] = data["risk_level"].fillna("Unknown").astype(str).str.title()
data["capacity_status"] = (
    data["opening_stock_kg"].fillna(0) + data["received_stock_kg"].fillna(0)
    > data["storage_capacity_kg"].fillna(float("inf"))
).map({True: "Over capacity", False: "Within capacity"})
data["delay_band"] = pd.cut(
    data["delivery_delay_days"].fillna(0),
    bins=[-1, 3, 7, 10, 60, float("inf")],
    labels=["0–3 days", "4–7 days", "8–10 days", "11–60 days", "60+ days"],
)

def clean_name(value):
    value = unicodedata.normalize("NFKD", str(value))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", value.lower())

st.subheader("Explore the data")
filter_cols = st.columns(4, gap="medium")
all_states = sorted(data["state"].dropna().astype(str).unique())
selected_states = filter_cols[0].multiselect("State", all_states, default=all_states, key="dash_states")
state_scope = data[data["state"].isin(selected_states)] if selected_states else data.iloc[0:0]
all_districts = sorted(state_scope["district"].dropna().astype(str).unique())
selected_districts = filter_cols[1].multiselect("District", all_districts, default=all_districts, key="dash_districts")
all_commodities = sorted(data["commodity"].dropna().astype(str).unique())
selected_commodities = filter_cols[2].multiselect("Commodity", all_commodities, default=all_commodities, key="dash_commodities")
min_month = data["month_date"].min().date()
max_month = data["month_date"].max().date()
month_range = filter_cols[3].date_input(
    "Month range", value=(min_month, max_month), min_value=min_month, max_value=max_month,
    key="dash_month_range",
)
if isinstance(month_range, tuple) and len(month_range) == 2:
    start_date, end_date = month_range
else:
    start_date = end_date = month_range

filtered = data[
    data["state"].isin(selected_states)
    & data["district"].isin(selected_districts)
    & data["commodity"].isin(selected_commodities)
    & data["month_date"].dt.date.between(start_date, end_date)
].copy()

if filtered.empty:
    st.warning("No records match these filters. Select at least one state, district and commodity, and widen the month range.")
    st.stop()

total_waste = float(filtered["wastage_kg"].sum())
total_distribution = float(filtered["distributed_stock_kg"].sum())
average_risk = (total_waste / total_distribution * 100) if total_distribution else 0.0
high_share = float((filtered["risk_level"] == "High").mean() * 100)
damaged_total = float(filtered["damaged_stock_kg"].sum())

st.subheader("At a glance")
kpis = st.columns(4, gap="medium")
kpis[0].metric("Total wastage", f"{total_waste:,.0f} kg")
kpis[1].metric("Average wastage share", f"{average_risk:.1f}%")
kpis[2].metric("High-risk records", f"{high_share:.1f}%")
kpis[3].metric("Damaged stock", f"{damaged_total:,.0f} kg")

COLORS = {"green": "#204F3E", "sage": "#6F9B83", "rust": "#B85F4C", "gold": "#D99A3D", "blue": "#3977A8"}
PLOT_BG = "#FBFAF5"
GRID = "#E1DFD4"

def polish(fig, height=390):
    fig.update_layout(
        height=height, paper_bgcolor=PLOT_BG, plot_bgcolor=PLOT_BG,
        font=dict(color="#203A30", size=12),
        margin=dict(l=22, r=18, t=48, b=35),
        legend=dict(bgcolor="rgba(0,0,0,0)", orientation="h", y=1.12, x=0),
    )
    fig.update_xaxes(gridcolor=GRID, zerolinecolor=GRID, title_font_color="#203A30")
    fig.update_yaxes(gridcolor=GRID, zerolinecolor=GRID, title_font_color="#203A30")
    return fig

st.subheader("India · State wastage map")
st.caption("States are shaded by the selected period's weighted wastage share. Only states represented in the filtered dataset are coloured. Boundary geometry: DataMeet India via GeoDataViewer (CC BY 2.5 India; 2011 boundary vintage).")
state_map = filtered.groupby("state", as_index=False).agg(
    wastage=("wastage_kg", "sum"), distribution=("distributed_stock_kg", "sum")
)
state_map["wastage_share"] = (state_map["wastage"] / state_map["distribution"].replace(0, float("nan"))) * 100

@st.cache_data(ttl=86400, show_spinner=False)
def load_india_geojson():
    url = "https://static.geodataviewer.com/datasets/india-states.geojson"
    with urlopen(url, timeout=12) as response:
        return json.loads(response.read().decode("utf-8"))

try:
    india_geo = load_india_geojson()
    feature_names = {}
    for feature in india_geo.get("features", []):
        props = feature.get("properties", {})
        feature_names[clean_name(props.get("shapeName", ""))] = props.get("shapeName", "")
    state_map["map_state"] = state_map["state"].map(lambda name: feature_names.get(clean_name(name)))
    map_data = state_map.dropna(subset=["map_state", "wastage_share"])
    if not map_data.empty:
        fig_map = px.choropleth(
            map_data, geojson=india_geo, locations="map_state",
            featureidkey="properties.shapeName", color="wastage_share",
            color_continuous_scale=["#E6F0E9", "#83B69A", "#246247", "#A94E3D"],
            hover_name="state",
            hover_data={"wastage_share": ":.2f", "wastage": ":,.0f", "distribution": ":,.0f", "map_state": False},
            labels={"wastage_share": "Wastage share (%)", "wastage": "Wastage (kg)", "distribution": "Distribution (kg)"},
        )
        fig_map.update_geos(fitbounds="locations", visible=False, bgcolor=PLOT_BG)
        fig_map.update_layout(height=520, paper_bgcolor=PLOT_BG, margin=dict(l=0, r=0, t=12, b=0), coloraxis_colorbar=dict(title="Wastage %"))
        st.plotly_chart(fig_map, use_container_width=True)
    else:
        st.info("No selected states could be matched to the map boundary names.")
except Exception:
    st.info("The state boundary file could not be loaded. The ranked state snapshot below remains available.")
top_state = state_map.sort_values("wastage_share", ascending=False).head(5)
st.dataframe(top_state.rename(columns={"state":"State","wastage":"Wastage (kg)","distribution":"Distribution (kg)","wastage_share":"Wastage share (%)"}), hide_index=True, use_container_width=True)

st.subheader("Seasonality · State × month")
heat = filtered.groupby(["state", "month"], as_index=False).agg(
    wastage=("wastage_kg", "sum"), distribution=("distributed_stock_kg", "sum")
)
heat["wastage_share"] = (heat["wastage"] / heat["distribution"].replace(0, float("nan"))) * 100
heat_pivot = heat.pivot(index="state", columns="month", values="wastage_share").fillna(0)
if not heat_pivot.empty:
    fig_heat = px.imshow(heat_pivot, aspect="auto", color_continuous_scale=["#F3F1E8", "#A9C9B2", "#204F3E"], labels=dict(x="Month", y="State", color="Wastage %"))
    polish(fig_heat, max(360, 28 * len(heat_pivot) + 110))
    st.plotly_chart(fig_heat, use_container_width=True)

st.subheader("Monthly wastage trend by commodity")
trend = filtered.groupby(["month_date", "commodity"], as_index=False).agg(wastage=("wastage_kg", "sum"))
fig_trend = px.line(trend, x="month_date", y="wastage", color="commodity", markers=True, color_discrete_sequence=[COLORS["green"], COLORS["rust"], COLORS["blue"], COLORS["gold"], COLORS["sage"]])
fig_trend.update_layout(xaxis_title="Month", yaxis_title="Wastage (kg)")
polish(fig_trend, 410)
st.plotly_chart(fig_trend, use_container_width=True)

st.subheader("Where wastage accumulates")
treemap_data = filtered.groupby(["state", "district", "block"], as_index=False).agg(wastage=("wastage_kg", "sum"))
treemap_data["block"] = treemap_data["block"].replace("", "Unknown block").fillna("Unknown block")
fig_tree = px.treemap(treemap_data, path=[px.Constant("India"), "state", "district", "block"], values="wastage", color="wastage", color_continuous_scale=["#E6F0E9", "#6F9B83", "#204F3E"], hover_data={"wastage": ":,.1f"})
fig_tree.update_layout(height=520, paper_bgcolor=PLOT_BG, margin=dict(l=8,r=8,t=35,b=8), font=dict(color="#203A30"))
st.plotly_chart(fig_tree, use_container_width=True)

st.subheader("District performance")
district_rank = filtered.groupby(["state", "district"], as_index=False).agg(
    wastage=("wastage_kg", "sum"), distribution=("distributed_stock_kg", "sum")
)
district_rank["wastage_share"] = (district_rank["wastage"] / district_rank["distribution"].replace(0, float("nan"))) * 100
district_rank = district_rank.dropna(subset=["wastage_share"])
best_worst_left, best_worst_right = st.columns(2, gap="medium")
with best_worst_left:
    st.markdown("**Top 10 · Highest wastage share**")
    st.dataframe(district_rank.nlargest(10, "wastage_share").rename(columns={"state":"State","district":"District","wastage":"Wastage (kg)","wastage_share":"Wastage (%)"}), hide_index=True, use_container_width=True)
with best_worst_right:
    st.markdown("**Bottom 10 · Lowest wastage share**")
    st.dataframe(district_rank.nsmallest(10, "wastage_share").rename(columns={"state":"State","district":"District","wastage":"Wastage (kg)","wastage_share":"Wastage (%)"}), hide_index=True, use_container_width=True)

st.subheader("Risk profile and operational drivers")
risk_col, scatter_col = st.columns(2, gap="medium")
with risk_col:
    risk_split = filtered["risk_level"].value_counts().rename_axis("Risk level").reset_index(name="Records")
    fig_risk = px.pie(risk_split, names="Risk level", values="Records", hole=.62, color="Risk level",
                      color_discrete_map={"Low":COLORS["sage"],"Medium":COLORS["gold"],"High":COLORS["rust"],"Unknown":"#A7AAA2"})
    fig_risk.update_traces(textposition="inside", textinfo="percent+label")
    fig_risk.update_layout(height=390, paper_bgcolor=PLOT_BG, margin=dict(l=10,r=10,t=30,b=10), font=dict(color="#203A30"))
    st.plotly_chart(fig_risk, use_container_width=True)
with scatter_col:
    fig_scatter = px.scatter(filtered, x="damaged_stock_kg", y="wastage_percent", color="risk_level",
                             size="wastage_kg", hover_data=["state","district","commodity","month"],
                             color_discrete_map={"Low":COLORS["sage"],"Medium":COLORS["gold"],"High":COLORS["rust"]})
    fig_scatter.update_layout(xaxis_title="Damaged stock (kg)", yaxis_title="Wastage (%)")
    polish(fig_scatter, 390)
    st.plotly_chart(fig_scatter, use_container_width=True)

delay_col, capacity_col = st.columns(2, gap="medium")
with delay_col:
    fig_delay = px.box(filtered, x="delay_band", y="wastage_percent", color="delay_band",
                       category_orders={"delay_band":["0–3 days","4–7 days","8–10 days","11–60 days","60+ days"]},
                       color_discrete_sequence=[COLORS["sage"],COLORS["blue"],COLORS["gold"],COLORS["rust"],COLORS["green"]])
    fig_delay.update_layout(xaxis_title="Delivery delay", yaxis_title="Wastage (%)", showlegend=False)
    polish(fig_delay, 390)
    st.plotly_chart(fig_delay, use_container_width=True)
with capacity_col:
    capacity_summary = filtered.groupby("capacity_status", as_index=False).agg(
        wastage=("wastage_kg","sum"), distribution=("distributed_stock_kg","sum"), records=("wastage_kg","size")
    )
    capacity_summary["wastage_share"] = (capacity_summary["wastage"] / capacity_summary["distribution"].replace(0,float("nan"))) * 100
    fig_capacity = px.bar(capacity_summary, x="capacity_status", y="wastage_share", color="capacity_status",
                          text=capacity_summary["wastage_share"].map(lambda x: f"{x:.1f}%" if pd.notna(x) else "N/A"),
                          color_discrete_map={"Over capacity":COLORS["rust"],"Within capacity":COLORS["green"]})
    fig_capacity.update_layout(xaxis_title="Storage status", yaxis_title="Wastage share (%)", showlegend=False)
    polish(fig_capacity, 390)
    st.plotly_chart(fig_capacity, use_container_width=True)

st.caption("All figures are calculated from the selected dataset records. Wastage share is total wastage divided by total distributed quantity; over-capacity means opening stock plus received stock exceeds stated storage capacity.")
