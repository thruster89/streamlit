"""
보험 현금흐름 대화형 분석 대시보드

실행 예시:
  기본 실행:
    streamlit run pvcf_dashboard.py

  DB 경로 미리 지정:
    streamlit run pvcf_dashboard.py -- --db path/to/pvcf.duckdb

  테이블까지 지정:
    streamlit run pvcf_dashboard.py -- --db path/to/pvcf.duckdb --table mart.PVCF_T

  포트 변경:
    streamlit run pvcf_dashboard.py --server.port 8502 -- --db path/to/pvcf.duckdb

  다크/라이트 테마:
    streamlit run pvcf_dashboard.py -- --theme dark

설치: pip install streamlit plotly duckdb pandas
"""

import argparse
import sys
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import duckdb
import os
import json

# ───────────────────────────────────────────
# CLI 인자 파싱
# streamlit은 자체 인자를 쓰므로 -- 이후 인자만 파싱
# ───────────────────────────────────────────
def parse_args():
    parser = argparse.ArgumentParser(
        prog="pvcf_dashboard",
        description="보험 현금흐름 분석 대시보드",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "--db",
        type=str,
        default=None,
        metavar="PATH",
        help="DuckDB 파일 경로 (미지정 시 사이드바에서 입력)\n예: --db C:/data/pvcf_smry.duckdb",
    )
    parser.add_argument(
        "--table",
        type=str,
        default=None,
        metavar="SCHEMA.TABLE",
        help="기본 선택 테이블 (미지정 시 사이드바에서 선택)\n예: --table mart.PVCF_T",
    )
    parser.add_argument(
        "--theme",
        choices=["dark", "light"],
        default="dark",
        help="UI 테마 (기본: dark)",
    )
    parser.add_argument(
        "--time-col",
        type=str,
        default=None,
        metavar="COLUMN",
        help="기본 시계열 컬럼명\n예: --time-col DRIVE_YM",
    )
    parser.add_argument(
        "--color-col",
        type=str,
        default=None,
        metavar="COLUMN",
        help="기본 색상 구분 컬럼명\n예: --color-col PF_DIV",
    )
    parser.add_argument(
        "--filter",
        nargs=2,
        action="append",
        metavar=("COLUMN", "VALUE"),
        default=[],
        help="초기 필터 (여러 개 가능)\n예: --filter EXE_IDNO 221 --filter RS_DIV_ID 109-2",
    )

    # Streamlit은 '--' 구분자를 제거하고 뒤 인자만 sys.argv에 넘겨줌
    # 예: streamlit run app.py -- --db foo.db
    #     -> sys.argv = ['app.py', '--db', 'foo.db']  (-- 없음)
    try:
        idx = sys.argv.index("--")
        args = parser.parse_args(sys.argv[idx + 1:])
    except ValueError:
        try:
            args = parser.parse_args(sys.argv[1:])
        except SystemExit:
            args = parser.parse_args([])

    return args

ARGS = parse_args()

# 초기 필터를 딕셔너리로 변환
INIT_FILTERS = {col: val for col, val in ARGS.filter} if ARGS.filter else {}

# session_state 초기화 (차트 유지용)
for _key in ["fig1", "fig2", "fig3", "agg1", "agg2", "agg3"]:
    if _key not in st.session_state:
        st.session_state[_key] = None

# ───────────────────────────────────────────
# 설정 자동 저장 / 불러오기
# ───────────────────────────────────────────
_CFG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".pvcf_dashboard_cfg.json")

def load_cfg() -> dict:
    try:
        if os.path.exists(_CFG_FILE):
            return json.load(open(_CFG_FILE, "r", encoding="utf-8"))
    except Exception:
        pass
    return {}

def save_cfg(data: dict):
    try:
        cur = load_cfg()
        cur.update(data)
        json.dump(cur, open(_CFG_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    except Exception:
        pass

_CFG = load_cfg()

# ───────────────────────────────────────────
# 페이지 설정
# ───────────────────────────────────────────
st.set_page_config(
    page_title="PVCF 분석 대시보드",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

_dark = ARGS.theme == "dark"
_bg       = "#0f1117"                                    if _dark else "#f7fafc"
_card_bg  = "linear-gradient(135deg, #1a1f2e, #252d3d)" if _dark else "linear-gradient(135deg, #ffffff, #edf2f7)"
_border   = "#2d3748"                                    if _dark else "#e2e8f0"
_lbl      = "#a0aec0"                                    if _dark else "#4a5568"

st.markdown(f"""
<style>
    .main {{ background-color: {_bg}; }}
    .stSelectbox label, .stMultiSelect label {{ font-weight: 600; color: {_lbl}; }}
    .metric-card {{
        background: {_card_bg};
        border: 1px solid {_border};
        border-radius: 12px;
        padding: 16px 20px;
        text-align: center;
    }}
    .section-header {{
        font-size: 13px;
        font-weight: 700;
        letter-spacing: 2px;
        text-transform: uppercase;
        color: #4a9eff;
        margin: 20px 0 8px 0;
    }}
</style>
""", unsafe_allow_html=True)

# ───────────────────────────────────────────
# 사이드바 — DB / 테이블 연결
# ───────────────────────────────────────────
with st.sidebar:
    st.title("⚙️ 데이터 연결")
    st.divider()

    # --db 경로 확장자로 DB 종류 자동 감지
    _db_options = ["DuckDB (.duckdb)", "CSV / Parquet 파일", "SQLite"]
    _sqlite_exts = (".db", ".sqlite", ".sqlite3", ".vdb", ".s3db")
    _csv_exts    = (".csv", ".parquet")
    if ARGS.db and ARGS.db.lower().endswith(_sqlite_exts):
        _db_default = 2  # SQLite
    elif ARGS.db and ARGS.db.lower().endswith(_csv_exts):
        _db_default = 1  # CSV
    else:
        _db_default = 0  # DuckDB

    # 저장된 설정 우선, ARGS 다음, 기본값 순
    _db_default_final = _CFG.get("db_type_idx", _db_default)
    db_type = st.radio("DB 종류", _db_options, index=_db_default_final,
                       on_change=lambda: save_cfg({"db_type_idx": _db_options.index(st.session_state.get("_db_type_radio", _db_options[_db_default_final]))}))

    conn = None
    df_raw = None

    if db_type == "DuckDB (.duckdb)":
        db_path = st.text_input("DB 파일 경로",
                                value=ARGS.db or _CFG.get("db_path", ""),
                                placeholder="예: C:/data/pvcf_smry.duckdb",
                                on_change=lambda: save_cfg({"db_path": st.session_state.get("_db_path_input", "")}))
        if db_path and os.path.exists(db_path):
            try:
                conn = duckdb.connect(db_path, read_only=True)
                # 테이블 목록 조회 (0행 제외)
                all_tables = conn.execute("""
                    SELECT table_schema || '.' || table_name as full_name
                    FROM information_schema.tables
                    WHERE table_type = 'BASE TABLE'
                    ORDER BY full_name
                """).df()["full_name"].tolist()
                tables = []
                for t in all_tables:
                    try:
                        cnt = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                        if cnt > 0:
                            tables.append(t)
                    except Exception:
                        pass
                st.success(f"✅ 연결 성공 ({len(tables)}개 테이블, 0행 제외)")
            except Exception as e:
                st.error(f"연결 실패: {e}")
                tables = []
        else:
            tables = []
            if db_path:
                st.warning("파일을 찾을 수 없습니다.")

    elif db_type == "CSV / Parquet 파일":
        uploaded = st.file_uploader("파일 업로드", type=["csv", "parquet"])
        if uploaded:
            if uploaded.name.endswith(".csv"):
                df_raw = pd.read_csv(uploaded)
            else:
                df_raw = pd.read_parquet(uploaded)
            tables = ["업로드된 파일"]
            st.success(f"✅ {len(df_raw):,}행 로드됨")
        else:
            tables = []

    else:  # SQLite
        db_path = st.text_input("SQLite 파일 경로",
                                value=ARGS.db or _CFG.get("db_path", ""),
                                placeholder="예: C:/data/pvcf.db")
        tables = []
        if db_path and os.path.exists(db_path):
            import sqlite3
            c = sqlite3.connect(db_path)
            all_tables = pd.read_sql("SELECT name FROM sqlite_master WHERE type='table'", c)["name"].tolist()
            tables = []
            for t in all_tables:
                try:
                    cnt = pd.read_sql(f"SELECT COUNT(*) as cnt FROM [{t}]", c)["cnt"][0]
                    if cnt > 0:
                        tables.append(t)
                except Exception:
                    pass
            conn = c
            st.success(f"✅ 연결 성공 ({len(tables)}개 테이블, 0행 제외)")

    st.divider()

    # 테이블 선택 - 저장값 우선
    if tables:
        default_table_idx = 0
        _saved_table = _CFG.get("table")
        if ARGS.table and ARGS.table in tables:
            default_table_idx = tables.index(ARGS.table)
        elif _saved_table and _saved_table in tables:
            default_table_idx = tables.index(_saved_table)
        selected_table = st.selectbox("📋 테이블 선택", tables, index=default_table_idx)
        save_cfg({"db_path": db_path, "table": selected_table,
                  "db_type_idx": _db_options.index(db_type)})
    else:
        selected_table = None
        st.info("DB를 먼저 연결하세요")


# ───────────────────────────────────────────
# 데이터 로드
# ───────────────────────────────────────────
@st.cache_data(show_spinner="데이터 불러오는 중...")
def load_table(db_path_or_type, table_name, db_type_str):
    if db_type_str == "DuckDB (.duckdb)":
        con = duckdb.connect(db_path_or_type, read_only=True)
        df = con.execute(f"SELECT * FROM {table_name}").df()
        con.close()
    elif db_type_str == "CSV / Parquet 파일":
        return None  # 이미 df_raw 있음
    else:
        import sqlite3
        con = sqlite3.connect(db_path_or_type)
        df = pd.read_sql(f"SELECT * FROM {table_name}", con)
    return df


# ───────────────────────────────────────────
# 메인 화면
# ───────────────────────────────────────────
st.title("📊 보험 현금흐름 분석 대시보드")

if not selected_table:
    st.info("👈 왼쪽 사이드바에서 DB와 테이블을 선택하세요.")
    st.stop()

# 데이터 로드
if df_raw is None:
    try:
        df_raw = load_table(db_path, selected_table, db_type)
    except Exception as e:
        st.error(f"데이터 로드 실패: {e}")
        st.stop()

st.caption(f"**{selected_table}** | {len(df_raw):,}행 × {len(df_raw.columns)}컬럼")

# ───────────────────────────────────────────
# 컬럼 자동 분류
# ───────────────────────────────────────────
all_cols = df_raw.columns.tolist()
numeric_cols = df_raw.select_dtypes(include="number").columns.tolist()
str_cols     = df_raw.select_dtypes(exclude="number").columns.tolist()

pv_cols      = [c for c in numeric_cols if c.startswith("PV_")]
# SEQ, ID, NO, CNT 등 키성 컬럼 제외
_key_suffixes = ("_SEQ", "_ID", "_NO", "_CD", "_YM", "_DT")
_key_words    = ("SEQ", "IDNO", "RUNSET", "INFRC")
nominal_cols  = [
    c for c in numeric_cols
    if not c.startswith("PV_")
    and not any(c.endswith(s) for s in _key_suffixes)
    and not any(k in c for k in _key_words)
]

# PV 매핑 딕셔너리
pv_map = {pv[3:]: pv for pv in pv_cols if pv[3:] in nominal_cols}

# ───────────────────────────────────────────
# STEP 1: 키 / 축 설정
# ───────────────────────────────────────────
st.subheader("① 키 컬럼 설정")
col1, col2, col3 = st.columns(3)

with col1:
    # PASS 포함 컬럼만 x축 후보로 (문자형/숫자형 모두 동일 기준)
    _time_candidates = [c for c in str_cols + numeric_cols if "PASS" in c]
    _saved_time = _CFG.get("time_col")
    _time_default = (
        _time_candidates.index(ARGS.time_col) if ARGS.time_col and ARGS.time_col in _time_candidates
        else _time_candidates.index(_saved_time) if _saved_time and _saved_time in _time_candidates
        else 0
    )
    time_col = st.selectbox(
        "📅 시계열 축 (x축)",
        _time_candidates,
        index=_time_default,
        help="DRIVE_YM, SETL_YM, PASS 등 시점 컬럼"
    )
    save_cfg({"time_col": time_col})

with col2:
    _color_opts = [None] + str_cols
    _saved_color = _CFG.get("color_col")
    _color_default = (
        _color_opts.index(ARGS.color_col) if ARGS.color_col and ARGS.color_col in _color_opts
        else _color_opts.index(_saved_color) if _saved_color and _saved_color in _color_opts
        else 0
    )
    color_col = st.selectbox(
        "🎨 구분 기준 (색상)",
        [None] + str_cols,
        index=_color_default,
        help="PF_DIV, RS_DIV_ID 등 그룹 컬럼"
    )
    save_cfg({"color_col": color_col})

with col3:
    _agg_opts = ["sum", "mean", "count"]
    _agg_default = _agg_opts.index(_CFG["agg_func"]) if _CFG.get("agg_func") in _agg_opts else 0
    agg_func = st.selectbox("집계 방식", _agg_opts, index=_agg_default)
    save_cfg({"agg_func": agg_func})

# ───────────────────────────────────────────
# STEP 2: 필터
# ───────────────────────────────────────────
# --filter 또는 저장된 필터 초기값 적용
_saved_filters = _CFG.get("filters", {})
_init_filter_cols = [c for c in (INIT_FILTERS or _saved_filters) if c in str_cols]

with st.expander("② 데이터 필터 (선택)", expanded=bool(_init_filter_cols)):
    filter_cols = st.multiselect("필터 적용할 컬럼", str_cols, default=_init_filter_cols)
    filters = {}
    fcols = st.columns(max(len(filter_cols), 1))
    for i, fc in enumerate(filter_cols):
        vals = df_raw[fc].dropna().unique().tolist()
        cli_default = (
            [INIT_FILTERS[fc]] if fc in INIT_FILTERS and INIT_FILTERS[fc] in vals
            else [v for v in _saved_filters.get(fc, []) if v in vals] or vals[:1]
        )
        selected_vals = fcols[i].multiselect(fc, vals, default=cli_default)
        filters[fc] = selected_vals
    save_cfg({"filters": {k: v for k, v in filters.items() if v}})

# 필터 적용
df = df_raw.copy()
for fc, vals in filters.items():
    if vals:
        df = df[df[fc].isin(vals)]

st.caption(f"필터 후: **{len(df):,}행**")

# ───────────────────────────────────────────
# STEP 3: 시각화할 컬럼 선택
# ───────────────────────────────────────────
st.subheader("③ 시각화 항목 선택")

tab1, tab2, tab3 = st.tabs(["📈 명목 vs PV 비교", "📊 현금흐름 구조", "🔢 다중 컬럼 비교"])

# ─── TAB 1: 명목 vs PV ───
with tab1:
    c1, c2 = st.columns(2)
    with c1:
        selected_nominal = st.multiselect(
            "명목 컬럼 선택",
            nominal_cols,
            default=[],
            help="PV_ 없는 원래 금액 컬럼"
        )
    with c2:
        # 선택한 명목에 대응하는 PV만 표시
        available_pv = [pv_map[n] for n in selected_nominal if n in pv_map]
        show_pv = st.toggle("현재가치(PV) 함께 표시", value=True)
        chart_type = st.radio("차트 타입", ["막대+라인(이중축)", "라인만", "막대만"], horizontal=True)
        zero_as_null = st.toggle("0값 구간 선 끊기", value=True,
                                  help="값이 0이면 NaN 처리 → 선이 끊겨서 표시됨")

    if selected_nominal and st.button("📊 차트 그리기", key="btn1", type="primary"):
        group_by = [time_col] + ([color_col] if color_col else [])
        agg = df.groupby(group_by)[selected_nominal + (available_pv if show_pv else [])].agg(agg_func).reset_index()
        agg["_nominal_sum"] = agg[selected_nominal].sum(axis=1)
        if show_pv and available_pv:
            agg["_pv_sum"] = agg[available_pv].sum(axis=1)

        # 0값 → NaN 처리 (선 끊기)
        if zero_as_null:
            agg["_nominal_sum"] = agg["_nominal_sum"].replace(0, float("nan"))
            if show_pv and available_pv:
                agg["_pv_sum"] = agg["_pv_sum"].replace(0, float("nan"))
        st.session_state["agg1"] = agg  # 저장

        if chart_type == "막대+라인(이중축)":
            fig = make_subplots(specs=[[{"secondary_y": True}]])
            colors = px.colors.qualitative.Vivid
            groups = agg[color_col].unique() if color_col else [None]
            for i, g in enumerate(groups):
                sub = agg[agg[color_col] == g] if color_col else agg
                label = str(g) if g else "전체"
                c = colors[i % len(colors)]
                fig.add_trace(go.Bar(
                    x=sub[time_col], y=sub["_nominal_sum"],
                    name=f"{label} 명목", marker_color=c, opacity=0.75
                ), secondary_y=False)
                if show_pv and available_pv:
                    fig.add_trace(go.Scatter(
                        x=sub[time_col], y=sub["_pv_sum"],
                        name=f"{label} PV", mode="lines+markers",
                        line=dict(color=c, dash="dot", width=2),
                        connectgaps=False
                    ), secondary_y=True)
            fig.update_layout(barmode="group", height=520,
                              title="명목 현금흐름 vs 현재가치(PV)",
                              xaxis_title=time_col)
            fig.update_yaxes(title_text="명목 금액", secondary_y=False)
            fig.update_yaxes(title_text="현재가치(PV)", secondary_y=True)
        else:
            y_col = "_nominal_sum"
            if chart_type == "라인만":
                fig = px.line(agg, x=time_col, y=y_col, color=color_col,
                              title="명목 현금흐름 추이", markers=True, height=520)
                # 0값 구간 선 끊기
                fig.update_traces(connectgaps=False)
            else:
                fig = px.bar(agg, x=time_col, y=y_col, color=color_col,
                             title="명목 현금흐름", barmode="group", height=520)

        st.session_state["fig1"] = fig

    # 저장된 차트 항상 표시
    if st.session_state["fig1"] is not None:
        agg = st.session_state.get("agg1")
        fig = st.session_state["fig1"]
        st.plotly_chart(fig, width='stretch')
        if agg is not None:
            st.markdown('<p class="section-header">요약 통계</p>', unsafe_allow_html=True)
            mc = st.columns(4)
            mc[0].metric("명목 합계", f"{agg['_nominal_sum'].sum():,.0f}")
            if show_pv and available_pv and "_pv_sum" in agg.columns:
                mc[1].metric("PV 합계", f"{agg['_pv_sum'].sum():,.0f}")
                ratio = agg['_pv_sum'].sum() / agg['_nominal_sum'].sum() * 100
                mc[2].metric("PV/명목 비율", f"{ratio:.1f}%")
            mc[3].metric("기간 수", f"{agg[time_col].nunique()}")


# ─── TAB 2: 현금흐름 구조 ───
with tab2:
    st.markdown("유입/유출 구조를 직접 구성하세요.")
    c1, c2 = st.columns(2)
    with c1:
        inflow_cols_sel = st.multiselect("💚 유입 항목 (음수로 표시)", nominal_cols,
                                          help="보험료 등")
    with c2:
        outflow_cols_sel = st.multiselect("🔴 유출 항목 (양수)", nominal_cols,
                                           help="보험금, 환급금, 비용 등")

    if (inflow_cols_sel or outflow_cols_sel) and st.button("📊 차트 그리기", key="btn2", type="primary"):
        group_by = [time_col]
        all_sel = inflow_cols_sel + outflow_cols_sel
        agg = df.groupby(group_by)[all_sel].agg(agg_func).reset_index()
        if inflow_cols_sel:
            agg["유입합계"] = -agg[inflow_cols_sel].sum(axis=1)
        if outflow_cols_sel:
            agg["유출합계"] =  agg[outflow_cols_sel].sum(axis=1)
        if inflow_cols_sel and outflow_cols_sel:
            agg["순현금흐름"] = agg["유입합계"] + agg["유출합계"]

        fig = go.Figure()
        if inflow_cols_sel:
            fig.add_trace(go.Bar(x=agg[time_col], y=agg["유입합계"],
                                  name="유입(음수)", marker_color="#3ecf8e"))
        if outflow_cols_sel:
            fig.add_trace(go.Bar(x=agg[time_col], y=agg["유출합계"],
                                  name="유출(양수)", marker_color="#ff6b6b"))
        if inflow_cols_sel and outflow_cols_sel:
            fig.add_trace(go.Scatter(x=agg[time_col], y=agg["순현금흐름"],
                                      name="순현금흐름", mode="lines+markers",
                                      line=dict(color="#f6c90e", width=3)))

        fig.update_layout(barmode="relative", height=520,
                          title="현금흐름 구조 (유입 vs 유출)",
                          xaxis_title=time_col, yaxis_title="금액")
        if inflow_cols_sel and outflow_cols_sel:
            agg["순현금흐름_누적"] = agg["순현금흐름"].cumsum()
            fig2 = px.area(agg, x=time_col, y="순현금흐름_누적",
                            title="순현금흐름 누적", height=350,
                            color_discrete_sequence=["#4a9eff"])
            fig2.add_hline(y=0, line_dash="dash", line_color="white", opacity=0.4)
            st.session_state["fig2"] = (fig, fig2)
        else:
            st.session_state["fig2"] = (fig, None)

    if st.session_state["fig2"] is not None:
        _f, _f2 = st.session_state["fig2"]
        st.plotly_chart(_f, width='stretch')
        if _f2 is not None:
            st.plotly_chart(_f2, width='stretch')


# ─── TAB 3: 다중 컬럼 비교 ───
with tab3:
    st.markdown("여러 컬럼을 한 화면에서 자유롭게 비교하세요.")

    selected_multi = st.multiselect(
        "비교할 컬럼들 선택 (명목 + PV 혼합 가능)",
        numeric_cols,
        default=[]
    )

    c_mode, c_norm, c_zero = st.columns([2, 1, 1])
    with c_mode:
        chart_mode = st.radio("표시 방식", ["각각 라인", "겹쳐보기", "막대 그룹"], horizontal=True)
    with c_norm:
        use_norm = st.toggle("정규화 (0~1)", value=False,
                             help="ON: 추세 비교 / OFF: 실제 금액 비교",
                             disabled=(chart_mode != "겹쳐보기"))
    with c_zero:
        zero_as_null3 = st.toggle("0값 구간 선 끊기", value=True,
                                  help="0값을 NaN 처리 → 선이 끊겨서 표시",
                                  key="zero_null3")

    # 버튼 클릭 시: 원본 agg만 저장 (0값 처리 전)
    if selected_multi and st.button("📊 차트 그리기", key="btn3", type="primary"):
        group_by = [time_col] + ([color_col] if color_col else [])
        agg_raw = df.groupby(group_by)[selected_multi].agg(agg_func).reset_index()
        st.session_state["agg3_raw"] = agg_raw
        st.session_state["multi_cols3"] = selected_multi
        st.session_state["time_col3"] = time_col
        st.session_state["color_col3"] = color_col

    # 원본 agg 있으면 토글/모드 변경 시 즉시 재렌더
    if st.session_state.get("agg3_raw") is not None:
        _agg_raw = st.session_state["agg3_raw"]
        _cols = st.session_state.get("multi_cols3", selected_multi)
        _tcol = st.session_state.get("time_col3", time_col)
        _ccol = st.session_state.get("color_col3", color_col)

        # 토글 상태 반영
        agg = _agg_raw.copy()
        if zero_as_null3:
            for col_name in _cols:
                if col_name in agg.columns:
                    agg[col_name] = agg[col_name].replace(0, float("nan"))

        if chart_mode == "각각 라인":
            n = len(_cols)
            cols_per_row = 2
            rows = (n + 1) // cols_per_row
            fig = make_subplots(rows=rows, cols=cols_per_row,
                                subplot_titles=_cols, shared_xaxes=True)
            for idx, col_name in enumerate(_cols):
                r, c_idx = divmod(idx, cols_per_row)
                groups = agg[_ccol].unique() if _ccol else [None]
                for g in groups:
                    sub = agg[agg[_ccol] == g] if _ccol else agg
                    fig.add_trace(go.Scatter(
                        x=sub[_tcol], y=sub[col_name],
                        name=f"{g or ''} {col_name}", mode="lines+markers",
                        showlegend=(idx == 0)
                    ), row=r+1, col=c_idx+1)
            fig.update_layout(height=300 * rows, title="컬럼별 개별 추이")

        elif chart_mode == "겹쳐보기":
            plot_df = agg.copy()
            if use_norm:
                for col_name in _cols:
                    mn, mx = plot_df[col_name].min(), plot_df[col_name].max()
                    plot_df[col_name] = (plot_df[col_name] - mn) / (mx - mn + 1e-9)
                y_label, fig_title = "정규화값 (0~1)", "겹쳐보기 - 정규화 비교"
            else:
                y_label, fig_title = "금액", "겹쳐보기 - 실제 금액 비교"
            df_long = plot_df.melt(
                id_vars=[_tcol] + ([_ccol] if _ccol else []),
                value_vars=_cols, var_name="항목", value_name=y_label
            )
            fig = px.line(df_long, x=_tcol, y=y_label,
                          color="항목", line_dash=_ccol if _ccol else None,
                          title=fig_title, markers=True, height=520)

        else:
            df_long = agg.melt(
                id_vars=[_tcol] + ([_ccol] if _ccol else []),
                value_vars=_cols, var_name="항목", value_name="금액"
            )
            fig = px.bar(df_long, x=_tcol, y="금액", color="항목",
                         barmode="group", facet_col=_ccol,
                         title="항목별 막대 비교", height=520)

        st.session_state["fig3"] = fig
        st.session_state["agg3"] = agg
        st.plotly_chart(fig, width='stretch')

        # 차트 저장
        st.markdown("##### 💾 차트 저장")
        dl1, dl2, dl3 = st.columns(3)

        # HTML (인터랙티브 그대로 저장)
        html_bytes = fig.to_html(include_plotlyjs="cdn").encode("utf-8")
        dl1.download_button("📄 HTML (인터랙티브)", data=html_bytes,
                            file_name="chart.html", mime="text/html")

        # CSV (집계 데이터)
        csv_bytes = agg.to_csv(index=False).encode("utf-8-sig")
        dl2.download_button("📊 CSV (데이터)", data=csv_bytes,
                            file_name="chart_data.csv", mime="text/csv")

        # PNG (정적 이미지) - kaleido 필요
        try:
            png_bytes = fig.to_image(format="png", scale=2)
            dl3.download_button("🖼️ PNG (이미지)", data=png_bytes,
                                file_name="chart.png", mime="image/png")
        except Exception:
            dl3.caption("PNG 저장:  필요")


# ───────────────────────────────────────────
# 데이터 미리보기
# ───────────────────────────────────────────
with st.expander("🔍 원본 데이터 미리보기"):
    st.dataframe(df.head(100), width='stretch')
    st.caption(f"표시: 상위 100행 / 전체 {len(df):,}행")

st.divider()
st.caption("📌 `streamlit run pvcf_dashboard.py` 로 실행 | pip install streamlit plotly duckdb pandas")