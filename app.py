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


def welcome_text(lang):
    if BOT_PROFILE == "gurmad":
        if lang == "so":
            return (
                "Ku soo dhawoow Gurmad Technology! ⭐ Technology made practical\n\n"
                "Waxaan bixinnaa tababar AI, xalal ganacsi, WhatsApp bots, "
                "websites iyo software, dugsiyada, isbitaalada iyo "
                "ganacsiyada yaryar.\n\n"
                "Fadlan dooro adeeg hoose, ama taabo Other haddii aad u "
                "baahan tahay wax kale."
            )
        return (
            "Welcome to Gurmad Technology! ⭐ Technology made practical\n\n"
            "We provide AI training, business solutions, WhatsApp bots, "
            "websites and software for schools, hospitals and small "
            "businesses.\n\n"
            "Please choose a service below, or tap Other if you need "
            "something else."
        )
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
    quick_replies = service_quick_replies() if qr == "services" else [
        {"content_type": "text", "title": "Menu", "payload": "MENU"},
        {"content_type": "text", "title": "Talk to human", "payload": "HUMAN"},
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
    lang = detect_language(text)
    state = sessions.get(sender, {"step": "menu"})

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
        sessions[sender] = {"step": "menu"}
        if state.get("human_handover"):
            if lang == "so":
                return "Waad ku mahadsan tahay! Qof ka tirsan kooxda ayaa halkan kugu soo jawaabi doona."
            return "Thank you! A person from the team will reply to you here."
        if lang == "so":
            return "Waad ku mahadsan tahay! Codsigaaga waa la diiwaangeliyay, kooxda ayaa kula soo xiriiri doonta."
        return "Thank you! Your request has been saved, and the team will get back to you."

    # 2) Greeting / menu.
    if low in ("menu", "get_started", "hi", "hello", "salaam", "salaamu caleykum", "start", "0"):
        sessions[sender] = {"step": "menu", "qr": "services"}
        return welcome_text(lang)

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

def whatsapp_reply_text(text):
    text = (text or "").strip()
    low = text.lower()
    lang = detect_language(text)
    keyword, campaign = campaign_for_text(text)
    if campaign:
        return campaign
    if low in ("hi", "hello", "salaam", "salaamu calaykum", "menu", "start"):
        return welcome_text(lang) + "\n\n" + menu_text(lang)
    if low.isdigit():
        items = KNOWLEDGE.get("menu", [])
        idx = int(low) - 1
        if 0 <= idx < len(items):
            item = items[idx]
            return item.get("answer_so") if lang == "so" and item.get("answer_so") else item.get("answer_en", "")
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
    items = KNOWLEDGE.get("menu", [])[:10]
    rows = [{"id": f"menu_{i+1}", "title": item["label"][:24]} for i, item in enumerate(items)]
    payload = {"messaging_product": "whatsapp", "to": to, "type": "interactive",
               "interactive": {"type": "list",
                               "header": {"type": "text", "text": "Gurmad Technology"},
                               "body": {"text": welcome_text(lang)},
                               "footer": {"text": "Technology made practical"},
                               "action": {"button": "Choose service" if lang != "so" else "Dooro adeeg",
                                          "sections": [{"title": "Services", "rows": rows}]}}}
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
                if reply.get("id", "").startswith("menu_"):
                    body = reply["id"].split("_", 1)[1]
                elif reply.get("title"):
                    body = reply["title"]
                print(f"[whatsapp] from={sender} text={body[:80]!r}")
                if not sender or not body:
                    continue
                try:
                    if body.strip().lower() in ("hi", "hello", "salaam", "menu", "start"):
                        send_whatsapp_list(sender, detect_language(body))
                    else:
                        send_whatsapp(sender, whatsapp_reply_text(body))
                except Exception as exc:
                    print(f"[whatsapp error] {exc}")
                    errors += 1
    if errors:
        return jsonify({"status": "error", "errors": errors}), 500
    return jsonify({"status": "ok"}), 200


@app.route("/admin/set-whatsapp-profile-photo", methods=["POST"])
def set_whatsapp_profile_photo():
    # One-time admin action approved by Yasin 2026-12-15; remove after use.
    if request.headers.get("X-Admin-Key") != "937fa25407c901244379064134c1fac5":
        return jsonify({"status": "forbidden"}), 403
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        return jsonify({"status": "error", "error": "whatsapp not configured"}), 500
    import base64 as _b64
    data = _b64.b64decode("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAIBAQIBAQICAgICAgICAwUDAwMDAwYEBAMFBwYHBwcGBwcICQsJCAgKCAcHCg0KCgsMDAwMBwkODw0MDgsMDAz/2wBDAQICAgMDAwYDAwYMCAcIDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAz/wAARCAKAAoADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD8N6KKK/TD5sKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKAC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")
    app_id = os.environ.get("META_APP_ID", "1439786958323561")
    base = f"https://graph.facebook.com/{GRAPH_API_VERSION}"
    auth = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    # 1) create resumable upload session
    r = requests.post(f"{base}/{app_id}/uploads", headers=auth, params={
        "file_name": "gurmad-whatsapp-profile-640.jpg",
        "file_length": len(data), "file_type": "image/jpeg"}, timeout=60)
    if not r.ok:
        return jsonify({"status": "error", "step": "session", "code": r.status_code, "body": r.text[:500]}), 502
    session_id = r.json().get("id", "")
    # 2) upload binary
    r = requests.post(f"{base}/{session_id}",
        headers={"Authorization": f"OAuth {WHATSAPP_TOKEN}", "file_offset": "0"},
        data=data, timeout=60)
    if not r.ok:
        return jsonify({"status": "error", "step": "upload", "code": r.status_code, "body": r.text[:500]}), 502
    handle = r.json().get("h", "")
    if not handle:
        return jsonify({"status": "error", "step": "handle", "body": r.text[:500]}), 502
    # 3) set profile photo
    r = requests.post(f"{base}/{WHATSAPP_PHONE_NUMBER_ID}/whatsapp_business_profile",
        headers=auth, json={"messaging_product": "whatsapp", "profile_picture_handle": handle}, timeout=60)
    if not r.ok:
        return jsonify({"status": "error", "step": "profile", "code": r.status_code, "body": r.text[:500]}), 502
    # 4) verify
    r = requests.get(f"{base}/{WHATSAPP_PHONE_NUMBER_ID}/whatsapp_business_profile",
        headers=auth, params={"fields": "profile_picture_url,about"}, timeout=60)
    return jsonify({"status": "ok", "profile": r.json()}), 200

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
