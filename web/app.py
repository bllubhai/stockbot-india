"""
StockBot India — local web dashboard.

A read-only, interactive view over the latest scan. It does not run scans or
trade; run a scan with `python3 main.py` first, then launch this to explore the
results in the browser.

    streamlit run web/app.py
    # or the convenience launcher:  python3 web_dashboard.py
"""

from __future__ import annotations

import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from web import data as D

st.set_page_config(
    page_title="StockBot India",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ----------------------------------------------------------------------------- styling
st.markdown(
    """
    <style>
      .stApp { background: #0b0e14; }
      .block-container { padding-top: 1.5rem; max-width: 1400px; }
      h1, h2, h3, h4 { color: #e8edf4 !important; letter-spacing: .2px; }
      .sb-hero {
        background: linear-gradient(110deg, #14532d 0%, #0b0e14 55%, #1e293b 100%);
        border: 1px solid #1f2937; border-radius: 16px;
        padding: 22px 28px; margin-bottom: 18px;
      }
      .sb-hero h1 { margin: 0; font-size: 30px; }
      .sb-hero .sub { color: #9aa6b8; font-size: 14px; margin-top: 4px; }
      .sb-kpi {
        background: #131722; border: 1px solid #232a39; border-radius: 14px;
        padding: 16px 18px; height: 100%;
      }
      .sb-kpi .label { color: #8b97a8; font-size: 12px; text-transform: uppercase; letter-spacing: .6px; }
      .sb-kpi .value { color: #f0f4fa; font-size: 28px; font-weight: 700; margin-top: 2px; }
      .sb-kpi .delta { font-size: 13px; margin-top: 2px; }
      .sb-chip {
        display: inline-block; padding: 2px 12px; border-radius: 999px;
        font-size: 13px; font-weight: 600; color: #06121e;
      }
      .sb-card {
        background: #131722; border: 1px solid #232a39; border-radius: 14px;
        padding: 14px 16px; margin-bottom: 10px;
      }
      .sig { padding: 1px 7px; border-radius: 6px; font-weight: 600; font-size: 12px; }
      div[data-testid="stMetricValue"] { font-size: 26px; }
      .stTabs [data-baseweb="tab"] { font-size: 15px; }
    </style>
    """,
    unsafe_allow_html=True,
)

PLOTLY_LAYOUT = dict(
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0)",
    font=dict(color="#c5cedb"),
    margin=dict(l=10, r=10, t=40, b=10),
)


@st.cache_data(ttl=120)
def get_frame():
    return D.load_frame()


@st.cache_data(ttl=120)
def get_records():
    return D.record_by_ticker()


@st.cache_data(ttl=300)
def get_history(ticker):
    return D.load_history(ticker)


@st.cache_data(ttl=900)
def get_ohlc(ticker, period):
    return D.fetch_ohlc(ticker, period)


@st.cache_data(ttl=120)
def get_comparison():
    return D.load_scan_comparison()


def chip(signal: str) -> str:
    c = D.SIGNAL_COLORS.get(signal, "#888")
    return f'<span class="sb-chip" style="background:{c}">{signal}</span>'


def kpi(col, label, value, delta_html=""):
    col.markdown(
        f'<div class="sb-kpi"><div class="label">{label}</div>'
        f'<div class="value">{value}</div>'
        f'<div class="delta">{delta_html}</div></div>',
        unsafe_allow_html=True,
    )


df = get_frame()
if df.empty:
    st.error(
        "No scan data found. Run a scan first:  `python3 main.py`  "
        "(or `python3 main.py --top 100` for a quick one), then refresh."
    )
    st.stop()

mtime = D.scan_mtime()
as_of = mtime.strftime("%d %b %Y, %I:%M %p") if mtime else "unknown"

# ----------------------------------------------------------------------------- hero
st.markdown(
    f"""
    <div class="sb-hero">
      <h1>📈 StockBot India <span style="color:#16c784">·</span>
        <span style="font-size:18px;color:#9aa6b8">Market Intelligence</span></h1>
      <div class="sub">Scan as of <b>{as_of}</b> &nbsp;•&nbsp; {len(df):,} NSE stocks analysed
        &nbsp;•&nbsp; read-only view over your latest local scan</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ----------------------------------------------------------------------------- sidebar filters
st.sidebar.header("Filters")
sectors = sorted(df["sector"].unique())
sel_sectors = st.sidebar.multiselect("Sector", sectors, default=sectors)
sel_signals = st.sidebar.multiselect("Signal", D.SIGNAL_ORDER, default=D.SIGNAL_ORDER)
min_conf = st.sidebar.slider("Min data confidence %", 0, 100, 0, 5)
search = st.sidebar.text_input("Search name / ticker").strip().lower()

f = df[df["sector"].isin(sel_sectors) & df["signal"].isin(sel_signals) & (df["confidence"] >= min_conf)]
if search:
    f = f[f["name"].str.lower().str.contains(search) | f["ticker"].str.lower().str.contains(search)]

st.sidebar.markdown(f"**{len(f):,}** of {len(df):,} stocks shown")
st.sidebar.caption(
    "This is algorithmic research for educational use only — not financial advice. "
    "Signals have not validated as predictive; treat scores as a screen, not a verdict."
)

# ----------------------------------------------------------------------------- tabs
tab_pulse, tab_sectors, tab_changes, tab_explore, tab_stock = st.tabs(
    ["🌡️  Market Pulse", "🧭  Sectors", "📈  Changes", "🔎  Explorer", "🔬  Deep Dive"]
)

# =================================================================== MARKET PULSE
with tab_pulse:
    bullish = f[f["signal"].isin(["STRONG BUY", "BUY"])]
    bearish = f[f["signal"].isin(["STRONG SELL", "SELL"])]
    breadth = (len(bullish) - len(bearish)) / len(f) * 100 if len(f) else 0
    breadth_color = "#16c784" if breadth >= 0 else "#ea3943"

    c1, c2, c3, c4 = st.columns(4)
    kpi(c1, "Stocks shown", f"{len(f):,}")
    kpi(
        c2,
        "Bullish",
        f"{len(bullish):,}",
        f'<span style="color:#16c784">{len(bullish)/len(f)*100:.0f}% of shown</span>' if len(f) else "",
    )
    kpi(
        c3,
        "Bearish",
        f"{len(bearish):,}",
        f'<span style="color:#ea3943">{len(bearish)/len(f)*100:.0f}% of shown</span>' if len(f) else "",
    )
    kpi(
        c4,
        "Market breadth",
        f"{breadth:+.0f}",
        f'<span style="color:{breadth_color}">bull − bear, % of universe</span>',
    )

    st.markdown("")
    g1, g2 = st.columns([1, 1.4])

    with g1:
        st.subheader("Signal distribution")
        counts = f["signal"].value_counts().reindex(D.SIGNAL_ORDER).fillna(0)
        donut = go.Figure(
            go.Pie(
                labels=counts.index.tolist(),
                values=counts.values.tolist(),
                hole=0.62,
                marker=dict(colors=[D.SIGNAL_COLORS[s] for s in counts.index]),
                sort=False,
                textinfo="value",
            )
        )
        donut.update_layout(**PLOTLY_LAYOUT, height=330, showlegend=True,
                            legend=dict(orientation="h", y=-0.1))
        st.plotly_chart(donut, width="stretch")

    with g2:
        st.subheader("Score distribution")
        hist = px.histogram(f, x="score", color="signal", nbins=40,
                            color_discrete_map=D.SIGNAL_COLORS,
                            category_orders={"signal": D.SIGNAL_ORDER})
        hist.update_layout(**PLOTLY_LAYOUT, height=330, bargap=0.02,
                           legend=dict(orientation="h", y=-0.25, title=None),
                           xaxis_title="Composite score", yaxis_title="Stocks")
        st.plotly_chart(hist, width="stretch")

    st.subheader("Today's movers")
    m1, m2, m3 = st.columns(3)
    with m1:
        st.caption("🚀 Top gainers (1D)")
        st.dataframe(
            f.nlargest(8, "change_1d")[["ticker", "change_1d", "signal"]]
            .rename(columns={"change_1d": "1D %"}),
            hide_index=True, width="stretch",
        )
    with m2:
        st.caption("📉 Top losers (1D)")
        st.dataframe(
            f.nsmallest(8, "change_1d")[["ticker", "change_1d", "signal"]]
            .rename(columns={"change_1d": "1D %"}),
            hide_index=True, width="stretch",
        )
    with m3:
        st.caption("⭐ Highest scores")
        st.dataframe(
            f.nlargest(8, "score")[["ticker", "score", "signal"]],
            hide_index=True, width="stretch",
        )

# =================================================================== SECTORS
with tab_sectors:
    st.subheader("Sector landscape")
    st.caption("Box size = number of stocks · colour = average composite score (greener is stronger).")

    agg = (
        f.groupby("sector", observed=True)
        .agg(count=("ticker", "size"), avg_score=("score", "mean"),
             avg_conf=("confidence", "mean"), avg_chg=("change_1d", "mean"))
        .reset_index()
        .sort_values("count", ascending=False)
    )

    if not agg.empty:
        tree = px.treemap(
            agg, path=["sector"], values="count", color="avg_score",
            color_continuous_scale=["#ea3943", "#f3b94d", "#16c784"],
            color_continuous_midpoint=agg["avg_score"].median(),
        )
        tree.update_layout(**PLOTLY_LAYOUT, height=420)
        tree.update_traces(textinfo="label+value")
        st.plotly_chart(tree, width="stretch")

    s1, s2 = st.columns(2)
    with s1:
        st.subheader("Average score by sector")
        bar = px.bar(agg.sort_values("avg_score"), x="avg_score", y="sector",
                     orientation="h", color="avg_score",
                     color_continuous_scale=["#ea3943", "#f3b94d", "#16c784"])
        bar.update_layout(**PLOTLY_LAYOUT, height=420, coloraxis_showscale=False,
                          xaxis_title="Avg score", yaxis_title=None)
        st.plotly_chart(bar, width="stretch")

    with s2:
        st.subheader("Signal mix by sector")
        cross = (
            f.groupby(["sector", "signal"], observed=True).size()
            .reset_index(name="n")
        )
        # share within each sector so big sectors don't wash out small ones
        totals = cross.groupby("sector", observed=True)["n"].transform("sum")
        cross["pct"] = cross["n"] / totals * 100
        heat = px.density_heatmap(
            cross, x="signal", y="sector", z="pct", histfunc="avg",
            category_orders={"signal": D.SIGNAL_ORDER},
            color_continuous_scale="Tealgrn",
        )
        heat.update_layout(**PLOTLY_LAYOUT, height=420, xaxis_title=None, yaxis_title=None,
                           coloraxis_colorbar=dict(title="% of sector"))
        st.plotly_chart(heat, width="stretch")

    st.subheader("Sector table")
    st.dataframe(
        agg.rename(columns={
            "sector": "Sector", "count": "Stocks", "avg_score": "Avg score",
            "avg_conf": "Avg confidence %", "avg_chg": "Avg 1D %",
        }).round(1),
        hide_index=True, width="stretch",
    )

# =================================================================== CHANGES
with tab_changes:
    st.subheader("What changed since the last scan")
    comp = get_comparison()
    if comp is None:
        st.info("Need at least two scans to compare. Run another scan in a few days — "
                "each scan appends to `data/scan_history.jsonl` and this fills in automatically.")
    else:
        prev_day, curr_day, cdf = comp
        names = {t: r.get("name", t) for t, r in get_records().items()}
        cdf = cdf.copy()
        cdf["name"] = cdf["ticker"].map(lambda t: names.get(t, t))

        st.caption(f"Comparing **{prev_day}** → **{curr_day}**  ·  {len(cdf):,} stocks in the latest scan")

        ups = cdf[cdf["status"] == "Upgrade"]
        downs = cdf[cdf["status"] == "Downgrade"]
        new_sb = cdf[(cdf["status"] == "New") & (cdf["curr_signal"] == "STRONG BUY")]

        k1, k2, k3, k4 = st.columns(4)
        kpi(k1, "Upgrades", f"{len(ups):,}",
            '<span style="color:#16c784">signal moved up</span>')
        kpi(k2, "Downgrades", f"{len(downs):,}",
            '<span style="color:#ea3943">signal moved down</span>')
        kpi(k3, "New STRONG BUYs", f"{len(new_sb):,}",
            '<span style="color:#16c784">fresh on the list</span>')
        kpi(k4, "Unchanged", f"{int((cdf['status'] == 'Unchanged').sum()):,}",
            '<span style="color:#8b97a8">same signal</span>')

        st.markdown("")
        rename = {"ticker": "Ticker", "name": "Company", "prev_signal": "Was",
                  "curr_signal": "Now", "prev_score": "Score was", "curr_score": "Score now",
                  "score_delta": "Δ score"}
        cols = ["ticker", "name", "prev_signal", "curr_signal", "prev_score", "curr_score", "score_delta"]
        score_cfg = {
            "Score was": st.column_config.NumberColumn(format="%.1f"),
            "Score now": st.column_config.NumberColumn(format="%.1f"),
            "Δ score": st.column_config.NumberColumn(format="%+.1f"),
        }

        cu, cd = st.columns(2)
        with cu:
            st.markdown("#### ⬆️ Upgrades")
            if len(ups):
                st.dataframe(
                    ups.sort_values(["rank_delta", "score_delta"], ascending=False)[cols].rename(columns=rename),
                    hide_index=True, width="stretch", height=320, column_config=score_cfg,
                )
            else:
                st.caption("No upgrades this scan.")
        with cd:
            st.markdown("#### ⬇️ Downgrades")
            if len(downs):
                st.dataframe(
                    downs.sort_values(["rank_delta", "score_delta"])[cols].rename(columns=rename),
                    hide_index=True, width="stretch", height=320, column_config=score_cfg,
                )
            else:
                st.caption("No downgrades this scan.")

        movers = cdf.dropna(subset=["score_delta"])
        mg, ml = st.columns(2)
        with mg:
            st.markdown("#### 🚀 Biggest score gains")
            st.dataframe(
                movers.nlargest(10, "score_delta")[cols].rename(columns=rename),
                hide_index=True, width="stretch", column_config=score_cfg,
            )
        with ml:
            st.markdown("#### 📉 Biggest score drops")
            st.dataframe(
                movers.nsmallest(10, "score_delta")[cols].rename(columns=rename),
                hide_index=True, width="stretch", column_config=score_cfg,
            )

        if len(new_sb):
            st.markdown("#### ✨ New STRONG BUYs (weren't in the previous scan)")
            st.dataframe(
                new_sb[["ticker", "name", "curr_signal", "curr_score"]].rename(
                    columns={"ticker": "Ticker", "name": "Company",
                             "curr_signal": "Signal", "curr_score": "Score"}),
                hide_index=True, width="stretch",
            )


# =================================================================== EXPLORER
with tab_explore:
    st.subheader("Stock explorer")
    st.caption("Sort any column. Use the sidebar to filter by sector, signal, confidence or search.")

    view = f.sort_values("score", ascending=False)[
        ["ticker", "name", "signal", "score", "confidence", "price", "change_1d",
         "upside_pct", "pe", "roe", "de_ratio", "sector"]
    ].rename(columns={
        "ticker": "Ticker", "name": "Company", "signal": "Signal", "score": "Score",
        "confidence": "Conf %", "price": "Price ₹", "change_1d": "1D %",
        "upside_pct": "Target upside %", "pe": "P/E", "roe": "ROE %",
        "de_ratio": "D/E", "sector": "Sector",
    })
    st.dataframe(
        view, hide_index=True, width="stretch", height=560,
        column_config={
            "Score": st.column_config.ProgressColumn(
                "Score", min_value=0, max_value=float(df["score"].max()), format="%.1f"),
            "Conf %": st.column_config.NumberColumn(format="%d%%"),
            "Price ₹": st.column_config.NumberColumn(format="₹%.1f"),
            "1D %": st.column_config.NumberColumn(format="%.2f%%"),
            "Target upside %": st.column_config.NumberColumn(format="%.1f%%"),
        },
    )
    st.download_button(
        "⬇️  Download filtered set (CSV)",
        view.to_csv(index=False).encode(),
        file_name="stockbot_filtered.csv",
        mime="text/csv",
    )

# =================================================================== DEEP DIVE
with tab_stock:
    records = get_records()
    options = f.sort_values("score", ascending=False)["ticker"].tolist() or df["ticker"].tolist()
    pick = st.selectbox(
        "Pick a stock",
        options,
        format_func=lambda t: f"{t} — {records.get(t, {}).get('name', t)}",
    )
    rec = records.get(pick, {})

    if rec:
        head = st.columns([2.2, 1, 1, 1])
        head[0].markdown(f"### {rec.get('name', pick)}")
        head[0].markdown(chip(rec.get("signal", "HOLD")), unsafe_allow_html=True)
        head[1].metric("Score", f"{rec.get('score', 0):.1f}")
        head[2].metric("Price", f"₹{rec.get('current_price', 0):,.1f}",
                       f"{rec.get('change_1d', 0):.2f}%")
        head[3].metric("Confidence", f"{rec.get('confidence', 0)}%")

        target = rec.get("target_price")
        if target and rec.get("current_price"):
            up = (target - rec["current_price"]) / rec["current_price"] * 100
            label = "DCF fair value" if rec.get("target_is_dcf") else "Analyst target"
            st.caption(f"🎯 {label}: ₹{target:,.1f}  ({up:+.1f}% vs price)"
                       + (f"  ·  DCF upside {rec['dcf_upside']:+.1f}%" if rec.get("dcf_upside") is not None else ""))

        left, right = st.columns([1, 1.3])

        # ---- factor radar
        with left:
            st.markdown("#### Factor breakdown")
            factors = rec.get("factors", {})
            if factors:
                names = list(factors.keys())
                vals = [factors[k].get("score", 0) for k in names]
                radar = go.Figure(go.Scatterpolar(
                    r=vals + vals[:1], theta=names + names[:1],
                    fill="toself", line=dict(color="#16c784"),
                    fillcolor="rgba(22,199,132,0.25)",
                ))
                radar.update_layout(**PLOTLY_LAYOUT, height=360,
                                    polar=dict(bgcolor="rgba(0,0,0,0)",
                                               radialaxis=dict(visible=True, gridcolor="#2a3344")))
                st.plotly_chart(radar, width="stretch")
                for fname, fdata in factors.items():
                    reason = fdata["reasons"][0] if fdata.get("reasons") else "—"
                    st.markdown(f"<div class='sb-card'><b>{fname}</b> · {fdata.get('score',0)}"
                                f"<br><span style='color:#9aa6b8'>{reason}</span></div>",
                                unsafe_allow_html=True)

        # ---- price chart + history
        with right:
            st.markdown("#### Price (6 months, live)")
            ohlc = get_ohlc(pick, "6mo")
            if ohlc is not None and not ohlc.empty:
                candle = go.Figure(go.Candlestick(
                    x=ohlc.index, open=ohlc["Open"], high=ohlc["High"],
                    low=ohlc["Low"], close=ohlc["Close"],
                    increasing_line_color="#16c784", decreasing_line_color="#ea3943",
                ))
                candle.update_layout(**PLOTLY_LAYOUT, height=320,
                                     xaxis_rangeslider_visible=False,
                                     yaxis_title="₹")
                st.plotly_chart(candle, width="stretch")
            else:
                st.info("Live price history unavailable (offline or rate-limited).")

            st.markdown("#### Score history")
            h = get_history(pick)
            if len(h) >= 2:
                line = go.Figure()
                line.add_trace(go.Scatter(x=h["date"], y=h["score"], mode="lines+markers",
                                          name="Score", line=dict(color="#5ad19a")))
                line.update_layout(**PLOTLY_LAYOUT, height=240, yaxis_title="Score")
                st.plotly_chart(line, width="stretch")
            else:
                st.caption("Not enough scan history yet — this stock has been scanned once.")

        # ---- chart read, news, filings
        chart = rec.get("chart_analysis") or {}
        if chart.get("signals"):
            st.markdown("#### 📊 Chart read")
            vcolor = {"bullish": "#16c784", "bearish": "#ea3943",
                      "caution": "#f3b94d", "neutral": "#8b97a8"}
            cols = st.columns(2)
            for i, s in enumerate(chart["signals"]):
                c = vcolor.get(s.get("verdict"), "#8b97a8")
                cols[i % 2].markdown(
                    f"<div class='sb-card'><span style='color:{c}'>●</span> "
                    f"<b>{s['name']}</b><br><span style='color:#9aa6b8'>{s['message']}</span></div>",
                    unsafe_allow_html=True,
                )

        cn, cf = st.columns(2)
        with cn:
            news = rec.get("news", []) or []
            if news:
                st.markdown("#### 📰 Recent news")
                for n in news[:6]:
                    st.markdown(f"- {n}")
        with cf:
            filings = rec.get("announcements", []) or []
            if filings:
                st.markdown("#### 🏛️ NSE filings")
                for fl in filings[:6]:
                    st.markdown(f"- {fl}")

st.caption("StockBot India · educational research tool · data: Yahoo Finance, NSE, Screener.in, Google News")
