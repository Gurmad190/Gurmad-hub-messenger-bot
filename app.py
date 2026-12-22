"""
Gurmad Messenger Bot - live Gurmad Technology profile.

This is the Messenger version of the Gurmad bot, NOT the WhatsApp bot.
Messenger and WhatsApp are separate Meta products with separate
webhooks, tokens, and test flows, even though they share a Meta app.

What this is:
  A small Flask server for the Facebook Messenger API (Send API).
  It answers FAQs, shows a numbered menu, collects inquiries, and
  hands over to a human. If no AI key is set, it uses the FAQ
  knowledge base only, so it never invents prices or dates.

Profiles:
  BOT_PROFILE=gurmad  -> Gurmad Technology Page (live, default)
  BOT_PROFILE=hub     -> Gurmad Educational Hub (legacy)
  BOT_PROFILE=school  -> Reusable template for a school in Garowe
                        (fill in knowledge/school.json first)

To go live you still need, with Yasin's approval:
  1. A Facebook Page to attach the bot to (create one, or use a
     Page you already manage)
  2. A Meta app with the Messenger product, subscribed to that Page
  3. A Page Access Token (never share it, never put it in code)
  4. This server on a public HTTPS URL, with the webhook verified
  5. App Review / permissions if Meta requires them for your use case

No secrets are stored in this file. Put them in a .env file.
"""

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "")
APP_SECRET = os.environ.get("APP_SECRET", "")
GRAPH_API_VERSION = os.environ.get("GRAPH_API_VERSION", "v21.0")
INQUIRY_WEBHOOK_URL = os.environ.get("INQUIRY_WEBHOOK_URL", "")
PAGE_ACCESS_TOKEN = os.environ.get("PAGE_ACCESS_TOKEN", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
BOT_PROFILE = os.environ.get("BOT_PROFILE", "gurmad").strip().lower()
PAGE_ID = os.environ.get("PAGE_ID", "")
PAGE_PROFILE_ID = os.environ.get("PAGE_PROFILE_ID", "61596833717211")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_VERIFY_TOKEN = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
# Public lead-magnet code/link sent by DM when someone comments CODE.
# These are public marketing values, not secrets; override in Render env.
LEAD_CODE = os.environ.get("LEAD_CODE", "VF3X6H")
LEAD_LINK = os.environ.get("LEAD_LINK", "https://teamily.ai/i/VF3X6H")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "data", "inquiries.jsonl")

sessions = {}

SOMALI_WORDS = {
    "salaam", "salaamu", "sidee", "qiimaha", "qiimo", "koorso",
    "koorsooyin", "isdiiwaan", "diiwaan", "galin", "halka",
    "xagee", "saacad", "saacadaha", "adeeg", "adeegyo",
    "caawimo", "qof", "shaqaale", "lacag", "kharash",
    "dugsiga", "iskuul", "arday", "waalid",
}


def load_knowledge():
    profile = BOT_PROFILE if BOT_PROFILE in ("gurmad", "school", "hub") else "gurmad"
    path = os.path.join(BASE_DIR, "knowledge", f"{profile}.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


KNOWLEDGE = load_knowledge()

def load_campaigns():
    path = os.path.join(BASE_DIR, "knowledge", "campaigns.json")
    try:
        with open(path, encoding="utf-8") as f:
            return {str(k).upper(): v for k, v in json.load(f).items()}
    except Exception:
        return {}

CAMPAIGNS = load_campaigns()

def campaign_for_text(text, comment=False):
    """Campaign keywords trigger only when they are the message itself.

    Messenger: the whole message must be the keyword (e.g. "CODE").
    Comments: the keyword must be the first word (e.g. "CODE please").
    A keyword inside a sentence ("I want an AI course", "This AI is
    great") must never hijack the conversation into a campaign DM.
    """
    words = re.findall(r"[A-Za-z]+", (text or "").upper())
    if not words:
        return None, None
    if comment:
        if words[0] in CAMPAIGNS:
            return words[0], CAMPAIGNS[words[0]]
        return None, None
    if len(words) == 1 and words[0] in CAMPAIGNS:
        return words[0], CAMPAIGNS[words[0]]
    return None, None


def detect_language(text):
    words = set(re.findall(r"[a-z]+", text.lower()))
    return "so" if words & SOMALI_WORDS else "en"


def save_inquiry(sender, data):
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    record = {
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "profile": BOT_PROFILE,
        "channel": "messenger",
        "sender_psid": sender,
        "name": data.get("name", ""),
        "topic": data.get("topic", ""),
        "details": data.get("details", ""),
        "human_handover": bool(data.get("human_handover")),
    }
    with open(DATA_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"[inquiry] topic={record['topic']} human={record['human_handover']}")
    if INQUIRY_WEBHOOK_URL:
        # Durable copy outside Render's ephemeral disk (e.g. a sheet,
        # database, or automation webhook the team controls).
        try:
            requests.post(INQUIRY_WEBHOOK_URL, json=record, timeout=10)
        except Exception as exc:
            print(f"[inquiry webhook error] {exc}")
    return record


SERVICE_BUTTONS_BY_PROFILE = {
    "hub": [
        ("Scholarships", "SCHOLARSHIP"),
        ("Admissions", "ADMISSIONS"),
        ("Visa Help", "VISA"),
        ("CV & Documents", "CV"),
        ("Study Abroad", "ABROAD"),
        ("Courses", "COURSES"),
        ("Other", "OTHER"),
        ("Talk to human", "HUMAN"),
    ],
    "gurmad": [
        ("AI Courses", "COURSES"),
        ("Business Solutions", "BUSINESS"),
        ("WhatsApp Bots", "WHATSAPP_BOTS"),
        ("Websites & Software", "WEBSITES"),
        ("Other", "OTHER"),
        ("Talk to human", "HUMAN"),
    ],
}

SERVICE_TOPICS_BY_PROFILE = {
    "hub": {
        "scholarship": "Scholarships",
        "admissions": "Admissions",
        "visa": "Visa Help",
        "cv": "CV & Documents",
        "abroad": "Study Abroad",
        "courses": "Courses",
    },
    "gurmad": {
        "courses": "AI Courses",
        "business": "Business Solutions",
        "whatsapp_bots": "WhatsApp Bots",
        "websites": "Websites & Software",
    },
}


def service_buttons():
    return SERVICE_BUTTONS_BY_PROFILE.get(BOT_PROFILE, SERVICE_BUTTONS_BY_PROFILE["gurmad"])


def service_topics():
    return SERVICE_TOPICS_BY_PROFILE.get(BOT_PROFILE, {})


def service_quick_replies():
    return [
        {"content_type": "text", "title": title, "payload": payload}
        for title, payload in service_buttons()
    ]



# --- Bilingual menu (Yasin spec, 2026-12-16), shared Messenger + WhatsApp ---
CONTACT_EN = ("Contact Gurmad Technology:\n"
              "Website: https://gurmadtechnology.online\n"
              "Email: gurmad@gurmadtechnology.online\n"
              "WhatsApp: +252 907 327 475\n"
              "Direct: https://wa.me/252907327475\n\n"
              "To request human assistance, send your name, business name, "
              "the service you need and a short project description.")
CONTACT_SO = ("La xiriir Gurmad Technology:\n"
              "Website: https://gurmadtechnology.online\n"
              "Email: gurmad@gurmadtechnology.online\n"
              "WhatsApp: +252 907 327 475\n"
              "Toos: https://wa.me/252907327475\n\n"
              "Si aad qof u codsato, soo dir magacaaga, magaca ganacsigaaga, "
              "adeegga aad u baahan tahay iyo sharax kooban oo mashruuca ah.")
MENU6 = [
    ("services", "Our Services", "Adeegyadayada",
     "Our services: AI solutions & automation, website & software development, training & courses, WhatsApp/Messenger bots, and digital transformation for businesses and individuals. Tell us what you need and we will suggest a practical first step. Prices are confirmed with each client before quoting.",
     "Adeegyadayada: xalalka AI iyo automation, website iyo software development, tababaro iyo koorsooyin, WhatsApp/Messenger bots, iyo digital transformation ganacsiyada iyo shakhsiyaadka. Noo sheeg waxaad u baahan tahay. Qiimaha waxaa lala xaqiijiyaa macaamiil kasta ka hor inta aan la sheegin."),
    ("ai", "AI Solutions & Automation", "Xalalka AI iyo Automation",
     "We build practical AI solutions and automation: WhatsApp and Messenger bots, AI assistants, and business workflow automation for schools, hospitals and small businesses. Share your business type and the problem you want to solve.",
     "Waxaan dhisnaa xalal AI iyo automation oo wax ku ool ah: WhatsApp iyo Messenger bots, AI assistants, iyo automation shaqada ganacsiga, dugsiyada, isbitaalada iyo ganacsiyada yaryar. Noo sheeg nooca ganacsigaaga iyo dhibaatada aad xallinayso."),
    ("websites", "Website & Software Development", "Website iyo Software Development",
     "We develop websites and practical software for schools, hospitals and small businesses, including AI and business automation. Tell us what you need built and the problem it should solve. Prices are confirmed with each client before quoting.",
     "Waxaan dhisnaa websites iyo software wax ku ool ah oo loogu talagalay dugsiyada, isbitaalada iyo ganacsiyada yaryar, oo ay ku jiraan AI iyo business automation. Noo sheeg waxaad u baahan tahay in la dhiso. Qiimaha waxaa lala xaqiijiyaa macaamiil kasta."),
    ("training", "Training & Courses", "Tababaro iyo Koorsooyin",
     "Gurmad AI Academy Course 01: AI Foundations & Productivity - 9 modules, 36 lessons, 6 weeks, for beginners: ChatGPT, prompt engineering, applied AI tools, AI agents and automation, ending with a Personal AI Workspace project and certificate (70% pass). For price and start date, send your name and WhatsApp number.",
     "Gurmad AI Academy Course 01: Aasaaska AI-ga iyo Adeegsigiisa Shaqada - 9 module, 36 cashar, 6 toddobaad, bilowga loogu talagalay: ChatGPT, prompt engineering, qalabka AI-ga, AI agents iyo automation, mashruuca Personal AI Workspace iyo shahaado (70% gudbid). Qiimaha iyo taariikhda bilowga, soo dir magacaaga iyo WhatsApp-kaaga."),
    ("contact", "Contact Our Team", "La Xiriir Kooxdayada", CONTACT_EN, CONTACT_SO),
    ("website", "Visit Our Website", "Booqo Website-kayaga",
     "Visit our website: https://gurmadtechnology.online",
     "Booqo website-kayaga: https://gurmadtechnology.online"),
]
BILINGUAL_WELCOME = ("Welcome to Gurmad Technology!\n"
                     "Ku soo dhawoow Gurmad Technology!\n\n"
                     "Please choose your preferred language.\n"
                     "Fadlan dooro luqadda aad rabto.")

def welcome_text(lang):
    if BOT_PROFILE == "gurmad":
        if lang == "so":
            return ("Ku soo dhawoow Gurmad Technology!\n\n"
                    "Waxaan bixinnaa xalal casri ah oo tiknoolajiyadeed, "
                    "kuwaas oo caawiya ganacsiyada iyo shakhsiyaadka.\n\n"
                    "Sideen maanta kuu caawin karnaa?\n\n" + "\n".join(
                        f"{i}. {so}" for i, (_k, _e, so, _a, _b) in enumerate(MENU6, 1)))
        return ("Welcome to Gurmad Technology!\n\n"
                "We provide practical technology solutions for businesses "
                "and individuals.\n\n"
                "How can we help you today?\n\n" + "\n".join(
                    f"{i}. {en}" for i, (_k, en, _s, _a, _b) in enumerate(MENU6, 1)))
    if lang == "so":
        return (
            "Ku soo dhawoow Gurmad Educational Hub! ⭐ Your Future, Our Guidance\n\n"
            "Waxaan ka caawinnaa ardayda deeqaha waxbarasho, oggolaanshaha "
            "jaamacadaha, fiisaha, CV iyo dukumentiyada, waxbarasho dibadda, "
            "iyo koorsooyinka.\n\n"
            "Fadlan dooro adeeg hoose, ama taabo Other haddii aad u baahan "
            "tahay wax kale."
        )
    return (
        "Welcome to Gurmad Educational Hub! ⭐ Your Future, Our Guidance\n\n"
        "We help students with scholarships, university admissions, visas, "
        "CV and documents, study abroad, and courses.\n\n"
        "Please choose a service below, or tap Other if you need something else."
    )


def send_messenger(recipient_id, text):
    """Send a text message with quick replies.

    The greeting uses the service buttons; every other message uses
    Menu / Talk to human. In demo mode (no token) just log it, so
    local tests never send anything to a real person.
    """
    if not PAGE_ACCESS_TOKEN:
        print(f"[DEMO - not sent to {recipient_id}] {text}")
        return {"demo": True}
    state = sessions.get(recipient_id, {})
    qr = state.pop("qr", None)
    lang = state.get("lang", "en")
    if qr == "language":
        quick_replies = [
            {"content_type": "text", "title": "🇬🇧 English", "payload": "LANG_EN"},
            {"content_type": "text", "title": "🇸🇴 Soomaali", "payload": "LANG_SO"},
        ]
    elif qr == "services":
        quick_replies = [
            {"content_type": "text",
             "title": (so if lang == "so" else en)[:20],
             "payload": "SVC_" + key.upper()}
            for key, en, so, _a, _b in MENU6
        ]
    else:
        quick_replies = [
            {"content_type": "text", "title": "Menu", "payload": "MENU"},
            {"content_type": "text",
             "title": "La hadal qof" if lang == "so" else "Talk to human",
             "payload": "HUMAN"},
        ]
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/me/messages"
    payload = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "message": {
            "text": text[:2000],
            "quick_replies": quick_replies,
        },
    }
    resp = requests.post(
        url,
        params={"access_token": PAGE_ACCESS_TOKEN},
        json=payload,
        timeout=20,
    )
    if not resp.ok:
        print(f"[send error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    return resp.json()


seen_comment_ids = set()
seen_message_ids = set()

def lead_dm_text():
    return (
        "Salaam! Waad ku mahadsan tahay comment-kaaga.\n\n"
        "Ku soo biir Teamily AI — 1 bil oo PLUS ah oo bilaash ah "
        "(ardaydu waa 2 bilood haddii ay education verification sameeyaan).\n\n"
        f"Link: {LEAD_LINK}\n"
        f"Code: {LEAD_CODE}\n\n"
        "Gurmad Technology — Technology made practical."
    )

def send_private_reply(comment_id, text):
    """DM the commenter via Meta private replies (one per comment)."""
    if not PAGE_ACCESS_TOKEN:
        print(f"[DEMO private reply to comment {comment_id}] {text}")
        return {"demo": True}
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{comment_id}/private_replies"
    resp = requests.post(url, params={"access_token": PAGE_ACCESS_TOKEN},
                         json={"message": text[:2000]}, timeout=20)
    if not resp.ok:
        print(f"[private reply error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    return resp.json()

def fetch_comment(comment_id):
    """Meta feed webhooks may omit the comment text; read it back.

    Returns (message, from_id). Raises on Graph failure so the webhook
    returns 500 and Meta retries instead of the DM being lost.
    """
    if not PAGE_ACCESS_TOKEN:
        return "", ""
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{comment_id}"
    resp = requests.get(url, params={"access_token": PAGE_ACCESS_TOKEN,
                                     "fields": "message,from"}, timeout=20)
    if not resp.ok:
        print(f"[comment fetch error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    data = resp.json()
    return (data.get("message") or "").strip(), str((data.get("from") or {}).get("id", ""))

def handle_feed_change(change):
    """Comment CODE on a Page post -> automatic DM with link/code."""
    if change.get("field") != "feed":
        return None
    value = change.get("value", {}) or {}
    print(f"[feed] item={value.get('item')} verb={value.get('verb')} "
          f"from={(value.get('from') or {}).get('id')} "
          f"message={(value.get('message') or '')[:80]!r} keys={sorted(value.keys())}")
    if value.get("item") != "comment" or value.get("verb") != "add":
        return None
    comment_id = value.get("comment_id", "")
    message = (value.get("message") or "").strip()
    from_id = str((value.get("from") or {}).get("id", ""))
    if not comment_id or comment_id in seen_comment_ids:
        return None
    if not message:
        # Live Meta payloads arrive without 'message' (verified in
        # Render logs 2026-12-12): fetch the comment text by ID.
        message, fetched_from = fetch_comment(comment_id)
        print(f"[feed] fetched comment={comment_id} message={message[:80]!r}")
        if fetched_from:
            from_id = fetched_from
    if from_id and from_id in (str(PAGE_ID), str(PAGE_PROFILE_ID)):
        return None  # never DM ourselves for the Page's own comments
    keyword, dm_text = campaign_for_text(message, comment=True)
    if not keyword:
        return None
    result = send_private_reply(comment_id, dm_text)
    seen_comment_ids.add(comment_id)  # only after a successful send
    print(f"[comment {keyword}] comment={comment_id} from={from_id} result={result}")
    return result

def menu_text(lang):
    items = KNOWLEDGE.get("menu", [])
    lines = []
    if lang == "so":
        lines.append(f"Ku soo dhawoow {KNOWLEDGE.get('business_name', '')}! Dooro:")
    else:
        lines.append(f"Welcome to {KNOWLEDGE.get('business_name', '')}! Choose:")
    for i, item in enumerate(items, start=1):
        lines.append(f"{i}. {item['label']}")
    lines.append("")
    if lang == "so":
        lines.append("Jawaab lambarka, tusaale: 1. Qof la hadal: qor 'human'.")
    else:
        lines.append("Reply with a number, e.g. 1. To talk to a person, type 'human'.")
    return "\n".join(lines)


def faq_answer(text, lang):
    low = text.lower()
    for faq in KNOWLEDGE.get("faqs", []):
        if any(k in low for k in faq.get("keywords", [])):
            return faq.get("answer_so") if lang == "so" and faq.get("answer_so") else faq.get("answer_en", "")
    return None


def service_answer(key, lang):
    """Short answer for a service-button tap, from the knowledge file."""
    if BOT_PROFILE == "gurmad":
        menu_by_key = {
            "courses": "Courses",
            "business": "Business solutions",
            "whatsapp_bots": "WhatsApp bots for businesses",
            "websites": "Websites & Software",
        }
        label = menu_by_key.get(key)
        for item in KNOWLEDGE.get("menu", []):
            if item.get("label") == label:
                return item.get("answer_so") if lang == "so" and item.get("answer_so") else item.get("answer_en", "")
    return faq_answer(key, lang)


def ai_answer(text, lang):
    if not OPENAI_API_KEY:
        return None
    try:
        import openai  # type: ignore
    except ImportError:
        return None
    lang_line = "Reply in Somali." if lang == "so" else "Reply in English."
    system = (
        f"You are the Messenger assistant for {KNOWLEDGE.get('business_name', '')} "
        f"in {KNOWLEDGE.get('location', '')}. {lang_line} "
        "Answer only from this information: "
        f"{json.dumps(KNOWLEDGE, ensure_ascii=False)[:6000]} "
        "Never invent a price, date, phone number, or fee. If the answer is "
        "not in the information, say you do not know and offer a human. "
        "Keep replies short, suitable for Messenger."
    )
    try:
        client = openai.OpenAI(api_key=OPENAI_API_KEY)
        resp = client.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
            max_tokens=300,
            temperature=0.3,
        )
        return resp.choices[0].message.content.strip()
    except Exception as exc:
        print(f"[AI error] {exc}")
        return None


def handle_message(sender, text):
    text = (text or "").strip()
    low = text.lower()
    state = sessions.get(sender, {"step": "menu"})
    lang = state.get("lang") or detect_language(text)

    # 1) An in-progress inquiry capture owns the message. A name or a
    #    description containing AI/COURSE/BOT/WEB must be saved, never
    #    hijacked into a campaign DM. "menu" cancels the capture.
    if state.get("step") in ("awaiting_name", "awaiting_details") and low != "menu":
        if state["step"] == "awaiting_name":
            state["name"] = text
            state["step"] = "awaiting_details"
            sessions[sender] = state
            if lang == "so":
                return "Mahadsanid. Hadda fadlan sharax waxaad u baahan tahay (koorso, adeeg, ama su'aal)."
            return "Thanks. Now please describe what you need (course, service, or question)."
        state["details"] = text
        save_inquiry(sender, state)
        notify_owner_lead("Messenger", sender, lang, state.get("topic", ""),
                          state.get("name", ""), "", text)
        sessions[sender] = {"step": "menu", "lang": lang}
        if state.get("human_handover"):
            if lang == "so":
                return "Waad ku mahadsan tahay! Qof ka tirsan kooxda ayaa halkan kugu soo jawaabi doona."
            return "Thank you! A person from the team will reply to you here."
        if lang == "so":
            return "Waad ku mahadsan tahay! Codsigaaga waa la diiwaangeliyay, kooxda ayaa kula soo xiriiri doonta."
        return "Thank you! Your request has been saved, and the team will get back to you."

    # 2) Language choice first, then greeting / menu.
    if low in ("lang_en", "lang_so", "english", "soomaali", "somali"):
        lang = "so" if low in ("lang_so", "soomaali", "somali") else "en"
        sessions[sender] = {"step": "menu", "qr": "services", "lang": lang}
        return welcome_text(lang)
    if low in ("menu", "get_started", "hi", "hello", "hey", "asc", "salaam",
               "salaamu caleykum", "asalaamu calaykum", "start", "bilow", "0"):
        sessions[sender] = {"step": "menu", "qr": "language"}
        return BILINGUAL_WELCOME
    if low.startswith("svc_"):
        key = low[4:]
        for k, _en, _so, ans_en, ans_so in MENU6:
            if k == key:
                if key == "website":
                    sessions[sender] = {"step": "menu", "qr": "services", "lang": lang}
                    return ans_so if lang == "so" else ans_en
                sessions[sender] = {"step": "awaiting_name", "topic": _so if lang == "so" else _en, "lang": lang}
                prompt = ("\n\nSi aan kuula soo xiriirno, fadlan magacaaga soo dir."
                          if lang == "so" else "\n\nTo follow up, please send your name.")
                return (ans_so if lang == "so" else ans_en) + prompt

    # 3) Human handover starts the same name/details capture, flagged.
    if low in ("human", "qof", "shaqaale", "agent", "talk to human", "la hadal qof"):
        sessions[sender] = {"step": "awaiting_name", "topic": "human_handover",
                            "human_handover": True}
        if lang == "so":
            return "Waad ku mahadsan tahay. Qof ka tirsan kooxda ayaa kula soo xiriiri doona. Fadlan magacaaga soo dir."
        return "Thank you. Someone from the team will reply to you here. Please send your name."

    # 4) Service buttons and typed service phrases.
    service_key = low if low in service_topics() else None
    if service_key is None and BOT_PROFILE == "gurmad":
        phrase_map = [
            (("ai course", "ai courses", "koorso"), "courses"),
            (("business solution", "business solutions"), "business"),
            (("whatsapp bot", "messenger bot"), "whatsapp_bots"),
            (("website", "web site", "software"), "websites"),
        ]
        for phrases, key in phrase_map:
            if any(ph in low for ph in phrases):
                service_key = key
                break
    if service_key:
        answer = service_answer(service_key, lang)
        topic = service_topics()[service_key]
        sessions[sender] = {"step": "awaiting_name", "topic": topic}
        name_prompt = ("Si aan kuula soo xiriirno, fadlan magacaaga soo dir."
                       if lang == "so" else
                       "To follow up on this, please send your name.")
        return f"{answer}\n\n{name_prompt}" if answer else name_prompt

    if low == "other":
        sessions[sender] = {"step": "awaiting_name", "topic": "Other"}
        if lang == "so":
            return "Fadlan magacaaga soo dir, kadibna sharax kooban waxaad u baahan tahay."
        return "Please send your name and, next, a short description of what you need."

    # 5) Campaign keywords: exact single-word messages only.
    keyword, dm_text = campaign_for_text(text)
    if keyword:
        return dm_text

    # 6) Numbered menu, FAQs, optional AI, fallback.
    menu = KNOWLEDGE.get("menu", [])
    if low.isdigit() and 1 <= int(low) <= len(menu):
        choice = menu[int(low) - 1]
        action = choice.get("action", "")
        if action == "human":
            sessions[sender] = {"step": "awaiting_name", "topic": "human_handover",
                                "human_handover": True}
            if lang == "so":
                return "Fadlan magacaaga soo dir si qofku kula soo xiriiro."
            return "Please send your name so a person can get back to you."
        if action == "inquiry":
            sessions[sender] = {"step": "awaiting_name", "topic": choice.get("label", "")}
            if lang == "so":
                return "Fadlan magacaaga soo dir."
            return "Please send your name."
        answer = choice.get("answer_so") if lang == "so" and choice.get("answer_so") else choice.get("answer_en", "")
        return answer or menu_text(lang)

    answer = faq_answer(text, lang)
    if answer:
        return answer
    answer = ai_answer(text, lang)
    if answer:
        return answer

    if lang == "so":
        return "Waan ka xumahay, jawaabtaas ma hayo hadda.\n\n" + menu_text("so")
    return "Sorry, I don't have that answer right now.\n\n" + menu_text("en")



# ---------------- WhatsApp channel (same Gurmad bot) ----------------

GREETINGS = {
    "asc", "asalaamu calaykum", "assalaamu calaykum", "salaamu calaykum",
    "asalamu alaikum", "assalamu alaikum", "salaam", "salam", "hi",
    "hello", "hey", "menu", "start", "bilow",
}


def whatsapp_reply_text(text, lang="so"):
    text = (text or "").strip()
    low = text.lower()
    keyword, campaign = campaign_for_text(text)
    if campaign:
        return campaign
    if low in GREETINGS:
        return welcome_text(lang) + "\n\n" + menu_text(lang)
    if low.isdigit():
        idx = int(low) - 1
        if 0 <= idx < len(MENU6):
            _k, _en, _so, ans_en, ans_so = MENU6[idx]
            return ans_so if lang == "so" else ans_en
    if low in ("human", "qof", "la hadal qof", "talk to human", "contact", "xiriir"):
        return CONTACT_SO if lang == "so" else CONTACT_EN
    for key, phrases in (("courses", ("ai course", "courses", "koorso")),
                         ("business", ("business", "ganacsi")),
                         ("whatsapp_bots", ("whatsapp bot", "whatsapp")),
                         ("websites", ("website", "software", "web"))):
        if any(ph in low for ph in phrases):
            ans = service_answer(key, lang)
            if ans:
                return ans
    ans = faq_answer(text, lang)
    if ans:
        return ans
    return menu_text(lang)


def send_whatsapp(to, text):
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        print(f"[whatsapp demo] to={to} text={text[:200]!r}")
        return {"demo": True}
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    resp = requests.post(url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
                         json={"messaging_product": "whatsapp", "to": to,
                               "type": "text", "text": {"body": text}}, timeout=20)
    if not resp.ok:
        print(f"[whatsapp send error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    return resp.json()


def send_whatsapp_list(to, lang="en"):
    """Interactive list menu (WhatsApp buttons/list) for services."""
    rows = [{"id": f"menu_{i+1}",
             "title": (so if lang == "so" else en)[:24],
             "description": (so if lang == "so" else en)[:72]}
            for i, (_k, en, so, _a, _b) in enumerate(MENU6)]
    payload = {"messaging_product": "whatsapp", "to": to, "type": "interactive",
               "interactive": {"type": "list",
                               "header": {"type": "text", "text": "Gurmad Technology"},
                               "body": {"text": welcome_text(lang)},
                               "footer": {"text": "Technology made practical"},
                               "action": {"button": "Choose service" if lang != "so" else "Dooro adeeg",
                                          "sections": [{"title": "Adeegyada" if lang == "so" else "Services", "rows": rows}]}}}
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        print(f"[whatsapp demo list] to={to} rows={len(rows)}")
        return {"demo": True}
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    resp = requests.post(url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
                         json=payload, timeout=20)
    if not resp.ok:
        print(f"[whatsapp list error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    return resp.json()


whatsapp_lang = {}
whatsapp_leads = {}
OWNER_WHATSAPP = "252907327475"


def notify_owner_lead(channel, sender, lang, topic, name, business, details):
    text = ("🔔 Lead cusub / New lead — Gurmad Technology\n"
            f"Channel: {channel}\nFrom: {sender}\nLanguage: {lang}\n"
            f"Service: {topic}\nName: {name}\nBusiness: {business}\n"
            f"Details: {details}")
    # Template first: free-form can be accepted by Meta then fail
    # async outside the 24h window with no error (seen 22 Dec 2026),
    # which silently lost a lead. Approved template delivers anytime.
    try:
        url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
        params = [name or "-", topic or "-", str(sender), business or "-", details or "-"]
        payload = {"messaging_product": "whatsapp", "to": OWNER_WHATSAPP,
                   "type": "template",
                   "template": {"name": "gurmad_lead_alert",
                                "language": {"code": "en_US"},
                                "components": [{"type": "body", "parameters": [
                                    {"type": "text", "text": v[:500]} for v in params]}]}}
        resp = requests.post(url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
                             json=payload, timeout=20)
        print(f"[lead notify] template status={resp.status_code}")
        resp.raise_for_status()
        return
    except Exception as exc:
        print(f"[lead notify] template failed ({exc}); trying free-form")
    try:
        send_whatsapp(OWNER_WHATSAPP, text)
        print("[lead notify] free-form sent")
    except Exception as exc:
        print(f"[lead notify error] {exc}")

def send_whatsapp_language_choice(to):
    """First step: choose Somali or English (Yasin, 2026-12-16)."""
    payload = {"messaging_product": "whatsapp", "to": to, "type": "interactive",
               "interactive": {"type": "button",
                               "header": {"type": "text", "text": "Gurmad Technology"},
                               "body": {"text": BILINGUAL_WELCOME},
                               "footer": {"text": "Technology made practical"},
                               "action": {"buttons": [
                                   {"type": "reply", "reply": {"id": "lang_so", "title": "🇸🇴 Soomaali"}},
                                   {"type": "reply", "reply": {"id": "lang_en", "title": "🇬🇧 English"}},
                               ]}}}
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        print(f"[whatsapp demo language] to={to}")
        return {"demo": True}
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    resp = requests.post(url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
                         json=payload, timeout=20)
    if not resp.ok:
        print(f"[whatsapp language error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    return resp.json()


@app.route("/whatsapp/webhook", methods=["GET"])
def verify_whatsapp_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge", "")
    if mode == "subscribe" and WHATSAPP_VERIFY_TOKEN and token == WHATSAPP_VERIFY_TOKEN:
        return challenge, 200
    return "verification failed", 403


@app.route("/whatsapp/webhook", methods=["POST"])
def receive_whatsapp_webhook():
    data = request.get_json(silent=True) or {}
    errors = 0
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                sender = msg.get("from", "")
                body = (msg.get("text") or {}).get("body", "")
                interactive = msg.get("interactive") or {}
                reply = interactive.get("list_reply") or interactive.get("button_reply") or {}
                reply_id = reply.get("id", "")
                if reply_id.startswith("menu_"):
                    body = reply_id.split("_", 1)[1]
                elif reply.get("title"):
                    body = reply["title"]
                print(f"[whatsapp] from={sender} text={body[:80]!r}")
                if not sender or not body:
                    continue
                try:
                    low = body.strip().lower().strip("!.")
                    lead = whatsapp_leads.get(sender)
                    if lead and low not in GREETINGS:
                        lang = whatsapp_lang.get(sender, "so")
                        if lead["step"] == "name":
                            lead["name"] = body; lead["step"] = "business"
                            send_whatsapp(sender, "Magaca ganacsigaaga?" if lang == "so" else "Your business name? (or 'none')")
                        elif lead["step"] == "business":
                            lead["business"] = body; lead["step"] = "details"
                            send_whatsapp(sender, "Sharax kooban mashruuca ama waxaad u baahan tahay:" if lang == "so" else "Briefly describe your project or what you need:")
                        else:
                            lead["details"] = body
                            save_inquiry(sender, {"name": lead["name"], "topic": lead["topic"],
                                                  "details": f"Business: {lead['business']} | {body}",
                                                  "channel": "whatsapp"})
                            notify_owner_lead("WhatsApp", sender, lang, lead["topic"],
                                              lead["name"], lead["business"], body)
                            whatsapp_leads.pop(sender, None)
                            send_whatsapp(sender, "Waad ku mahadsan tahay! Macluumaadkaaga waa la diray kooxda Gurmad Technology, si dhakhso ah ayay kula soo xiriiri doonaan." if lang == "so" else "Thank you! Your details have been sent to the Gurmad Technology team, who will contact you soon.")
                        continue
                    if reply_id in ("lang_so", "lang_en") or low in ("soomaali", "somali", "english", "ingiriisi"):
                        lang = "so" if reply_id == "lang_so" or low in ("soomaali", "somali") else "en"
                        whatsapp_lang[sender] = lang
                        send_whatsapp_list(sender, lang)
                    elif low in GREETINGS:
                        send_whatsapp_language_choice(sender)
                    elif low.isdigit() and 1 <= int(low) <= len(MENU6):
                        lang = whatsapp_lang.get(sender, "so")
                        key, en, so, ans_en, ans_so = MENU6[int(low) - 1]
                        send_whatsapp(sender, ans_so if lang == "so" else ans_en)
                        if key != "website":
                            whatsapp_leads[sender] = {"step": "name", "topic": so if lang == "so" else en}
                            send_whatsapp(sender, "Si aan kuula soo xiriirno, fadlan magacaaga soo dir:" if lang == "so" else "To follow up, please send your name:")
                    else:
                        send_whatsapp(sender, whatsapp_reply_text(body, whatsapp_lang.get(sender, "so")))
                except Exception as exc:
                    print(f"[whatsapp error] {exc}")
                    errors += 1
    if errors:
        return jsonify({"status": "error", "errors": errors}), 500
    return jsonify({"status": "ok"}), 200


@app.route("/", methods=["GET"])
def health():
    return jsonify({"status": "ok", "channel": "messenger", "profile": BOT_PROFILE, "demo_mode": not bool(PAGE_ACCESS_TOKEN), "whatsapp_configured": bool(WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID)})


@app.route("/webhook", methods=["GET"])
def verify_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")
    if mode == "subscribe" and token == VERIFY_TOKEN:
        return challenge, 200
    return "Verification failed", 403


@app.route("/webhook", methods=["POST"])
def receive_webhook():
    raw = request.get_data() or b""
    if APP_SECRET:
        signature = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(
            APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            print("[webhook] rejected: bad signature")
            return jsonify({"status": "forbidden"}), 403
    else:
        print("[security] APP_SECRET not set - webhook signature not verified")
    data = request.get_json(silent=True) or {}
    if data.get("object") != "page":
        return jsonify({"status": "ignored"}), 200
    errors = 0
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            try:
                handle_feed_change(change)
            except Exception as exc:
                errors += 1
                print(f"[feed error] {exc}")
        events = list(entry.get("messaging", [])) + list(entry.get("standby", []))
        for event in events:
            sender = event.get("sender", {}).get("id", "")
            message = event.get("message", {})
            if message.get("is_echo"):
                continue
            mid = message.get("mid", "")
            if mid and mid in seen_message_ids:
                continue
            if event.get("postback"):
                text = event["postback"].get("payload", "")
            elif message.get("quick_reply"):
                text = message["quick_reply"].get("payload", "")
            else:
                text = message.get("text", "")
            if sender and text:
                try:
                    reply = handle_message(sender, text)
                    send_messenger(sender, reply)
                    if mid:
                        seen_message_ids.add(mid)  # only after success
                except Exception as exc:
                    errors += 1
                    print(f"[webhook error] {exc}")
    if errors:
        # Non-200 makes Meta retry; dedupe above prevents double replies
        # for the events that already succeeded.
        return jsonify({"status": "error", "errors": errors}), 500
    return jsonify({"status": "received"}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    print(f"Messenger bot profile: {BOT_PROFILE} | Demo mode: {not bool(PAGE_ACCESS_TOKEN)}")
    app.run(host="0.0.0.0", port=port)
