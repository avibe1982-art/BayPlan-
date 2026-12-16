import streamlit as st
import fitz
import re, io
from collections import defaultdict

st.set_page_config(page_title='Bayplan Analyzer', page_icon='🚢', layout='wide')
st.markdown('<style>html, body, [class*=\"css\"] {direction: rtl; text-align: right;} .stApp {direction: rtl;} </style>', unsafe_allow_html=True)
st.title('מנתח Bayplan')
st.caption('אב־טיפוס לבדיקה — העלאת PDF, זיהוי ראשוני והפקת קובץ מסומן')
st.warning('גרסת בדיקה: זיהוי מיקומי הטקסט עדיין אינו מאומת לחישוב תנועות מנוף. אין להשתמש בתוצאה זו לצורך תפעולי לפני אימות.')

uploaded = st.file_uploader('העלה קובץ Bayplan בפורמט PDF', type=['pdf'])


def detect_type(text):
    t = text.upper()
    if 'POD = ILHBT' in t or 'POD=ILHBT' in t:
        return 'פריקה'
    if 'POL = ILHBT' in t or 'POL=ILHBT' in t:
        return 'טעינה'
    ports = re.findall(r'\b[A-Z]{3}\b', t)
    return 'טעינה' if len(set(ports)) > 1 else 'לא זוהה בוודאות'


def extract_first_page_text(doc):
    return '\n'.join(p.get_text() for p in doc)


def collect_bay_headers(page):
    # Header is the isolated bay number followed by the parenthesized paired bay and tier code.
    words = page.get_text('words')
    hits = []
    for i, w in enumerate(words):
        token = w[4].strip()
        if re.fullmatch(r'\d{2}', token) and int(token) % 2 == 1:
            x0,y0,x1,y1,_,block,line,word = w
            nearby = [z for z in words if abs(z[1]-y0) < 2.5 and 0 <= z[0]-x1 < 35]
            if any(re.fullmatch(r'\(\d{2}\)', z[4]) for z in nearby):
                hits.append({'bay':int(token),'x':(x0+x1)/2,'y':(y0+y1)/2})
    # De-duplicate same heading found through nearby words.
    out=[]
    for h in sorted(hits,key=lambda a:(round(a['y']/4),a['x'])):
        if not any(z['bay']==h['bay'] and abs(z['x']-h['x'])<20 and abs(z['y']-h['y'])<12 for z in out): out.append(h)
    return out


def analyze(doc):
    result=[]
    for pno,page in enumerate(doc):
        words=page.get_text('words')
        headers=collect_bay_headers(page)
        boxes=[]
        for w in words:
            if w[4].upper() in ('HBT',):
                x=(w[0]+w[2])/2; y=(w[1]+w[3])/2
                if headers:
                    h=min(headers,key=lambda h:abs(h['x']-x)+0.35*abs(h['y']-y))
                    boxes.append((x,y,h['bay']))
        result.append({'page':pno,'headers':headers,'hbt':boxes,'word_count':len(words)})
    return result

if uploaded:
    raw=uploaded.getvalue()
    try:
        doc=fitz.open(stream=raw,filetype='pdf')
        text=extract_first_page_text(doc)
        op=detect_type(text)
        st.success(f'קובץ נטען בהצלחה · {len(doc)} עמודים · סוג משוער: {op}')
        report=analyze(doc)
        total=sum(len(p['hbt']) for p in report)
        c1,c2,c3=st.columns(3)
        c1.metric('עמודים',len(doc)); c2.metric('מופעי HBT שזוהו',total); c3.metric('סוג פעולה משוער',op)
        st.subheader('בדיקת זיהוי לפי עמוד')
        for item in report:
            bybay=defaultdict(int)
            for _,_,bay in item['hbt']: bybay[bay]+=1
            with st.expander(f"עמוד {item['page']+1} — {len(item['hbt'])} מופעי HBT"):
                st.write('כותרות Bay שזוהו:', ', '.join(f"{x['bay']:02d}" for x in item['headers']) or 'לא זוהו')
                st.write('מופעי HBT לפי Bay בודד (זיהוי ראשוני):')
                st.json({f'{k:02d}':v for k,v in sorted(bybay.items())})
        st.info('השלב הבא בפיתוח הוא כיול מיקום כל תא לפי מבנה הגריד, קו הסיפון, סימני +, והזוגות המקבילים. רק לאחר מכן יוצגו כמויות 20ft/40ft, Twin ומרפסות.')
        # Preserve original PDF pages and geometry; add only a small diagnostic stamp in margins.
        out=fitz.open(stream=raw,filetype='pdf')
        for i,p in enumerate(out):
            p.insert_text((18, p.rect.height-14), 'BAYPLAN TOOL - PRELIMINARY TEXT DETECTION ONLY', fontsize=6, color=(0.55,0.15,0.15), overlay=True)
        b=io.BytesIO(out.tobytes(garbage=4,deflate=True))
        st.download_button('הורד PDF לבדיקה (המקור נשמר)',b.getvalue(),file_name='bayplan_preliminary_check.pdf',mime='application/pdf')
    except Exception as e:
        st.error(f'לא ניתן לקרוא את הקובץ: {e}')
else:
    st.write('לאחר העלאת הקובץ יוצגו פרטי הזיהוי והבדיקות הראשוניות.')

st.divider()
st.caption('הקובץ המקורי אינו משתנה; בשלב זה הפלט הוא בדיקת זיהוי בלבד ולא דוח תפעולי מאומת.')
