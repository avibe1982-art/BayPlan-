import re
from html import escape
from pathlib import Path

import pymupdf as fitz
import streamlit as st

from bayplan_counts import add_totals, summarize_slots, summarize_totals, work_bay_label
from bayplan_empty_preview import count_empty_containers
from bayplan_pdf import BayplanParseError, parse_bayplan


st.set_page_config(page_title="מפת מחסני האונייה", page_icon="🚢", layout="wide")
st.markdown(
    """
    <style>
    .stApp { background: #f3f6fa; }
    .block-container { max-width: 1500px; padding-top: 2rem; }
    [data-testid="stMarkdownContainer"] { direction: rtl; text-align: right; }
    .intro { background: #102b4e; color: white; border-radius: 18px; padding: 22px 26px; }
    .intro h1 { color: white; margin: 0 0 6px; font-size: 30px; }
    .intro p { color: #c9daea; margin: 0; }
    .legend { color: #596e85; margin: 0 0 12px; font-size: 14px; }
    .ship-scroll { overflow-x: auto; direction: ltr; border: 1px solid #dfe7ef;
        background: white; border-radius: 16px; padding: 18px; }
    .ship-matrix { display: flex; width: max-content; min-width: 100%; gap: 5px;
        align-items: stretch; font-family: Arial, sans-serif; font-size: 13px; }
    .ship-labels { position: sticky; left: 0; z-index: 2; background: white;
        box-shadow: 4px 0 8px #1836550d; padding-right: 7px; min-width: 138px; }
    .ship-label, .ship-value { height: 39px; display: flex; align-items: center;
        justify-content: center; border-radius: 7px; margin-bottom: 5px; }
    .ship-label { direction: rtl; justify-content: flex-start; padding: 0 9px;
        color: #435972; background: #f1f5f9; font-weight: 600; }
    .ship-label.heading { background: #102b4e; color: white; }
    .bay-column { width: 82px; flex: 0 0 82px; }
    .ship-value { background: #edf4fb; color: #17314c; font-weight: 700;
        font-variant-numeric: tabular-nums; }
    .ship-value.heading { background: #244763; color: white; font-size: 12px; direction: ltr; }
    .ship-value.total { background: #e6f4f1; color: #147c6c; }
    .ship-value.moves { background: #eaf0ff; color: #315eb7; }
    .ship-value.twins { background: #f6f0ff; color: #7658a3; }
    .ship-value.empties { background: #e5f7ea; color: #2a8050; }
    .ship-value.zero { color: #9aa9b8; }
    .ship-note { direction: rtl; color: #65768b; font-size: 13px; margin-top: 12px; }
    </style>
    <div class="intro">
      <h1>מפת מחסני האונייה</h1>
      <p>פריקה וטעינה באותה מפת מחסנים</p>
    </div>
    """,
    unsafe_allow_html=True,
)


def analyze(raw):
    with fitz.open(stream=raw, filetype="pdf") as doc:
        text = "\n".join(page.get_text() for page in doc).upper()
        if re.search(r"\bPOD\s*=", text):
            operation = "פריקה"
        elif re.search(r"\bPOL\s*=", text):
            operation = "טעינה"
        else:
            raise ValueError("לא זוהו POD או POL בקובץ, ולכן סוג הפעולה אינו ברור.")
        slots, headers_by_page = parse_bayplan(doc, discharge=operation == "פריקה")
        grouped = summarize_slots(slots)
        for headers in headers_by_page:
            for header in headers:
                group = work_bay_label(header["bay"])
                grouped.setdefault(
                    group,
                    {"on_deck": add_totals({}, {}), "under_deck": add_totals({}, {})},
                )
        if not grouped:
            raise ValueError("לא זוהו מחסני Bay בקובץ.")
        empties = count_empty_containers(doc, headers_by_page, slots)
        return operation, len(doc), grouped, summarize_totals(grouped), empties


def analyze_baplie(raw):
    text = raw.decode("ascii", errors="strict")
    if "BAPLIE:" not in text:
        raise ValueError("קובץ ה־EDI אינו מזוהה כהודעת BAPLIE.")

    records = []
    current = None
    for segment in text.replace("'", "\n").splitlines():
        segment = segment.strip()
        if segment.startswith("LOC+147+"):
            if current is not None:
                records.append(current)
            match = re.match(r"LOC\+147\+(\d{2})(\d{2})(\d{2})", segment)
            current = {
                "position": tuple(map(int, match.groups())) if match else None,
                "load_port": None,
                "has_container": False,
            }
        elif current is not None and segment.startswith("LOC+9+"):
            current["load_port"] = segment.split("+", 2)[2]
        elif current is not None and segment.startswith("EQD+CN+"):
            current["has_container"] = True
    if current is not None:
        records.append(current)

    loading_records = [
        record for record in records
        if record["load_port"] == "ILHBT" and record["has_container"]
    ]
    if not loading_records:
        raise ValueError("לא נמצאו בקובץ מכולות לטעינה בנמל ILHBT.")

    grouped = {}
    for record in loading_records:
        if record["position"] is None:
            raise ValueError("נמצאה מכולה לטעינה ב־ILHBT ללא מיקום Bay תקין.")
        group = work_bay_label(record["position"][0])
        decks = grouped.setdefault(
            group, {"on_deck": add_totals({}, {}), "under_deck": add_totals({}, {})}
        )
        decks["under_deck"]["containers"] += 1
    return grouped, summarize_totals(grouped)


def render_matrix(
    discharge_groups, loading_groups, discharge_empties, loading_empties,
    has_discharge=True, has_loading=True, movements_available=True,
    empties_available=True,
):
    ordered = sorted(
        discharge_groups.keys() | loading_groups.keys(),
        key=lambda group: int(group.split("-")[0]),
        reverse=True,
    )
    rows = [
        ("ביחד · מכולות", "total"),
        ("תנועות · ביחד", "moves"),
        ("מחסן / Bay", "heading"),
        ("פריקה · מכולות", ""),
        ("טעינה · מכולות", ""),
        ("מכולות ריקות", "empties"),
        ("Twins · ביחד", "twins"),
    ]
    labels = "".join(
        f'<div class="ship-label {style}">{escape(label)}</div>'
        for label, style in rows
    )
    columns = []
    for group in ordered:
        discharge = discharge_groups.get(group)
        loading = loading_groups.get(group)
        discharge_total = (
            add_totals(discharge["under_deck"], discharge["on_deck"])
            if discharge is not None
            else None
        )
        loading_total = (
            add_totals(loading["under_deck"], loading["on_deck"])
            if loading is not None
            else None
        )
        combined = (
            add_totals(discharge_total or {}, loading_total or {})
            if (not has_discharge or discharge_total is not None)
            and (not has_loading or loading_total is not None)
            else None
        )
        values = (
            (combined["containers"] if combined is not None else "—", "total"),
            (
                combined["moves_20ft"] + combined["moves_40ft"]
                if combined is not None and movements_available
                else "—",
                "moves",
            ),
            (group.replace("-", "–"), "heading"),
            (discharge_total["containers"] if discharge_total is not None else "—", ""),
            (loading_total["containers"] if loading_total is not None else "—", ""),
            (
                discharge_empties.get(group, 0) + loading_empties.get(group, 0)
                if combined is not None and empties_available
                else "—",
                "empties",
            ),
            (
                combined["twin_moves"]
                if combined is not None and movements_available
                else "—",
                "twins",
            ),
        )
        cells = "".join(
            f'<div class="ship-value {style} {"zero" if value == 0 else ""}">'
            f"{escape(str(value))}</div>"
            for value, style in values
        )
        columns.append(f'<div class="bay-column">{cells}</div>')
    return (
        '<div class="ship-scroll" role="region" aria-label="סיכום מחסני האונייה" '
        'tabindex="0"><div class="ship-matrix">'
        f'<div class="ship-labels">{labels}</div>{"".join(columns)}'
        "</div></div>"
    )


st.markdown("#### העלאת תוכניות האונייה")
upload_columns = st.columns(2)
with upload_columns[0]:
    discharge_file = st.file_uploader("קובץ פריקה · POD", type=["pdf"], key="discharge")
with upload_columns[1]:
    loading_file = st.file_uploader(
        "קובץ טעינה · POL (PDF או EDI/BAPLIE)",
        type=["pdf", "edi", "txt"],
        key="loading",
    )
st.caption("קובצי המקור אינם משתנים.")

single_file = (discharge_file is None) != (loading_file is None)
calculate_single = False
if single_file:
    st.info("הועלה קובץ אחד. לחץ על הכפתור כדי לחשב את הנתונים של הקובץ שהועלה.")
    calculate_single = st.button("חשב לפי הקובץ שהועלה", type="primary")

if discharge_file is None and loading_file is None:
    st.info("העלה קובץ פריקה, קובץ טעינה או את שניהם כדי לראות את מפת הכמויות.")
elif single_file and not calculate_single:
    pass
else:
    try:
        discharge_groups, loading_groups = {}, {}
        discharge_empties, loading_empties = {}, {}
        discharge_totals = summarize_totals({})
        loading_totals = summarize_totals({})
        descriptions = []
        loading_is_edi = bool(
            loading_file is not None
            and Path(loading_file.name).suffix.lower() in {".edi", ".txt"}
        )
        with st.spinner("מזהה את קבוצות ה־Bay ומחשב כמויות..."):
            if discharge_file is not None:
                (discharge_type, discharge_pages, discharge_groups, discharge_totals,
                 discharge_empties) = analyze(discharge_file.getvalue())
                if discharge_type != "פריקה":
                    raise ValueError("בקובץ הפריקה לא זוהה POD. נא לבחור קובץ פריקה מתאים.")
                descriptions.append(f"פריקה: {Path(discharge_file.name).name} ({discharge_pages} עמודים)")
            if loading_file is not None:
                if loading_is_edi:
                    loading_groups, loading_totals = analyze_baplie(
                        loading_file.getvalue()
                    )
                    descriptions.append(
                        f"טעינה מ־ILHBT: {Path(loading_file.name).name}"
                    )
                else:
                    (loading_type, loading_pages, loading_groups, loading_totals,
                     loading_empties) = analyze(loading_file.getvalue())
                    if loading_type != "טעינה":
                        raise ValueError("בקובץ הטעינה לא זוהה POL. נא לבחור קובץ טעינה מתאים.")
                    descriptions.append(
                        f"טעינה: {Path(loading_file.name).name} ({loading_pages} עמודים)"
                    )
        st.success(" · ".join(descriptions))
        metrics = st.columns(5)
        for column, label, value in zip(
            metrics,
            ("פריקה · מכולות", "טעינה · מכולות", "ביחד · מכולות", "תנועות ביחד", "Twins ביחד"),
            (
                discharge_totals["containers"] if discharge_file is not None else "—",
                loading_totals["containers"] if loading_file is not None else "—",
                discharge_totals["containers"] + loading_totals["containers"],
                (
                    discharge_totals["total_moves"] + loading_totals["total_moves"]
                    if not loading_is_edi
                    else "—"
                ),
                (
                    discharge_totals["twin_moves"] + loading_totals["twin_moves"]
                    if not loading_is_edi
                    else "—"
                ),
            ),
        ):
            column.metric(label, value)
        st.markdown("### מפת הכמויות לפי מחסן")
        note = (
            "המחסנים מסודרים לפי מספר Bay יורד. "
            "הסימן — מציין קובץ שלא הועלה או קבוצה שלא זוהתה באחד הקבצים, לא אפס. "
            "כשהועלה קובץ אחד, הסיכומים מחושבים על פיו בלבד. "
        )
        if loading_is_edi:
            note += (
                "בקובץ EDI מוצגות מכולות לטעינה ב־ILHBT בלבד. "
                "הקובץ אינו מספק כאן חישוב תנועות, Twins או זיהוי ריקות; "
            )
        note += (
            "Twins ביחד הוא סכום ה־Twins שחושבו בכל קובץ בנפרד; "
            "אין חיבור מכולות מפריקה וטעינה ל־Twin אחד. "
            "מכולות ריקות הן מכולות פעילות שסומנו בירוק בקבצים שהועלו; "
            "הן כבר נכללות בכמות הכללית. "
            "זו טבלת קבוצות מזוהות, לא שרטוט מבני מדויק של האונייה."
        )
        st.markdown(
            '<p class="legend">כל עמודה מייצגת קבוצת Bay מזוהה. '
            'אפשר לגלול אופקית כדי לראות את כל המחסנים.</p>'
            + render_matrix(
                discharge_groups, loading_groups, discharge_empties, loading_empties,
                has_discharge=discharge_file is not None,
                has_loading=loading_file is not None,
                movements_available=not loading_is_edi,
                empties_available=not loading_is_edi,
            )
            + f'<p class="ship-note">{escape(note)}</p>',
            unsafe_allow_html=True,
        )
        st.warning(
            ("ודא ששני הקבצים שייכים לאותה אונייה והפלגה; התאמה זו אינה נבדקת אוטומטית. "
             if not single_file else "")
            +
            "יש לאמת את הכמויות מול תוכנית האונייה "
            "לפני שימוש תפעולי. הפקת PDF מסומן נשארת באפליקציה הקיימת."
        )
    except (fitz.FileDataError, BayplanParseError, ValueError) as error:
        st.error(f"לא ניתן לנתח את הקובץ: {error}")
