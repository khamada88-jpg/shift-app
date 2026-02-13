import streamlit as st
import pandas as pd
import pulp
import jpholiday
import calendar
from datetime import date, timedelta
import math

# --- ページ設定 ---
st.set_page_config(page_title="勤務表作成", layout="wide")
st.title("勤務表作成システム")

# --- 初期データ ---
if "staff_df" not in st.session_state:
    st.session_state.staff_df = pd.DataFrame({
        "名前": ["濵田", "佐藤", "堀江", "猪瀬(時短2h)", "小野寺(新人)"],
        "タイプ": ["フルタイム", "フルタイム", "フルタイム", "時短(-2h)", "フルタイム"],
        "新人": [False, False, False, False, True],
        "休職": [False, True, False, False, False]
    })

if "hope_df" not in st.session_state:
    st.session_state.hope_df = pd.DataFrame()

# --- サイドバー：設定 ---
st.sidebar.header("設定")
today = date.today()
next_m = today.replace(day=1) + timedelta(days=32)
year = st.sidebar.number_input("年", 2025, 2030, next_m.year)
month = st.sidebar.number_input("月", 1, 12, next_m.month)

# スタッフ編集
st.sidebar.markdown("---")
edited_staff = st.sidebar.data_editor(
    st.session_state.staff_df,
    num_rows="dynamic",
    column_config={
        "タイプ": st.column_config.SelectboxColumn(options=["フルタイム", "時短(-1h)", "時短(-2h)"], required=True),
        "新人": st.column_config.CheckboxColumn("新人(夕方NG)"),
        "休職": st.column_config.CheckboxColumn("休職(除外)")
    },
    key="staff_editor"
)
st.session_state.staff_df = edited_staff

# 稼働メンバー計算
active = edited_staff[edited_staff["休職"] == False]
cnt = len(active)
st.sidebar.info(f"稼働メンバー: {cnt}名")

# --- ボタン ---
st.sidebar.markdown("---")
if st.sidebar.button("設定反映 / リセット", type="primary"):
    st.session_state.hope_df = pd.DataFrame() 
    st.rerun()

# --- メインエリア：希望休入力 ---
st.header("1. 希望休入力")

# 日付リスト
last_day = calendar.monthrange(year, month)[1]
dates = [date(year, month, d) for d in range(1, last_day + 1)]
input_dates = [d for d in dates if d.weekday() != 6] 
row_labels = [f"{d.day}日" for d in input_dates]
col_names = edited_staff["名前"].tolist()

# データ整合性チェック
current_df = st.session_state.hope_df
if current_df.empty or len(current_df) != len(row_labels) or len(current_df.columns) != len(col_names):
    st.session_state.hope_df = st.session_state.hope_df.reindex(index=row_labels, columns=col_names).fillna(False)

# フォーム入力（チェックボックスが消えるのを防ぐ）
with st.form("hope_input_form"):
    edited_hope_input = st.data_editor(
        st.session_state.hope_df,
        height=600,
        use_container_width=True,
        key="hope_editor_widget"
    )
    submitted = st.form_submit_button("保存")
    if submitted:
        st.session_state.hope_df = edited_hope_input
        st.success("保存しました")


# --- シフト作成ロジック ---
def solve():
    prob = pulp.LpProblem("Shift", pulp.LpMinimize)
    x = {}
    
    # 稼働係数マップ
    fte_map = {
        "フルタイム": 1.0,
        "時短(-1h)": 0.875,
        "時短(-2h)": 0.75
    }

    # 変数定義
    for _, s in active.iterrows():
        for d in dates:
            x[s["名前"], d] = pulp.LpVariable(f"x_{s['名前']}_{d}", 0, 1, pulp.LpBinary)

    # 制約
    for d in dates:
        # 日曜休み
        if d.weekday() == 6:
            for _, s in active.iterrows():
                prob += x[s["名前"], d] == 0
            continue

        # 希望休
        day_lbl = f"{d.day}日"
        if day_lbl in st.session_state.hope_df.index:
            for _, s in active.iterrows():
                if s["名前"] in st.session_state.hope_df.columns:
                    if st.session_state.hope_df.at[day_lbl, s["名前"]]:
                        prob += x[s["名前"], d] == 0

        # ★合計FTE >= 2.0 (1.75の日を作らない)
        daily_fte_sum = pulp.lpSum([x[s["名前"], d] * fte_map[s["タイプ"]] for _, s in active.iterrows()])
        prob += daily_fte_sum >= 2.0

        # 新人ルール
        seniors = active[(active["タイプ"]=="フルタイム") & (active["新人"]==False)]["名前"]
        newbies = active[active["新人"]==True]["名前"]
        for n in newbies:
            if len(seniors) > 0:
                prob += x[n, d] <= pulp.lpSum([x[s, d] for s in seniors])

    # 土日祝の平準化（均等に割り振る）
    hols = [d for d in dates if d.weekday()>=5 or jpholiday.is_holiday(d)]
    limit = pulp.LpVariable("limit", 0, 31, pulp.LpInteger)
    for _, s in active.iterrows():
        prob += pulp.lpSum([x[s["名前"], d] for d in hols]) <= limit
    prob += limit

    return prob.solve(pulp.PULP_CBC_CMD(msg=0)), x

# --- 実行ボタン ---
st.header("2. シフト作成")
if st.button("作成開始", type="primary"):
    if cnt == 0:
        st.error("稼働スタッフがいません。")
    else:
        with st.spinner("計算中..."):
            status, res = solve()
        
        if status == 1:
            st.success("作成完了")
            
            data = []
            
            for d in dates:
                r = {"日付": f"{d.day}日"}
                w_names = []
                
                for _, s in edited_staff.iterrows():
                    nm = s["名前"]
                    if s["休職"]:
                        r[nm] = "休職"
                        continue
                    
                    if res[nm, d].value() == 1:
                        r[nm] = "出"
                        w_names.append(nm)
                    else:
                        r[nm] = "公休" if d.weekday() == 6 else "休"
                
                r["出勤人数"] = int(len(w_names)) 
                data.append(r)
            
            df_res = pd.DataFrame(data).set_index("日付")
            
            def color(v):
                if v == "出": return "background-color: #ccffcc; color: green; font-weight: bold"
                if v == "公休": return "background-color: #ffcccc"
                if v == "休": return "background-color: #eeeeee; color: gray"
                return ""

            st.dataframe(df_res.style.map(color))
            csv = df_res.to_csv().encode('utf-8-sig')
            st.download_button("CSVダウンロード", csv, f"shift_{year}_{month}.csv", "text/csv")
        else:
            st.error("条件が厳しすぎます。希望休を減らしてください。")