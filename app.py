"""
Gurmad Messenger Bot - starter version (NOT live yet).

This is the Messenger version of the Gurmad bot, NOT the WhatsApp bot.
Messenger and WhatsApp are separate Meta products with separate
webhooks, tokens, and test flows, even though they share a Meta app.

What this is:
  A small Flask server for the Facebook Messenger API (Send API).
  It answers FAQs, shows a numbered menu, collects inquiries, and
  hands over to a human. If no AI key is set, it uses the FAQ
  knowledge base only, so it never invents prices or dates.

Profiles:
  BOT_PROFILE=hub     -> Gurmad Educational Hub (the chosen Page)
  BOT_PROFILE=gurmad  -> Gurmad Technology demo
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

import json
import os
import re
import secrets
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Import storage after dotenv so local DATABASE_URL settings are loaded first.
from storage import (
    claim_event, complete_event, get_campaign, register_campaign,
    release_event, storage_status,
)

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "gurmad-messenger-verify-change-me")
PAGE_ACCESS_TOKEN = os.environ.get("PAGE_ACCESS_TOKEN", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
BOT_PROFILE = os.environ.get("BOT_PROFILE", "gurmad").strip().lower()
PAGE_ID = os.environ.get("PAGE_ID", "")
GRAPH_API_VERSION = os.environ.get("GRAPH_API_VERSION", "v27.0").strip()
CAMPAIGN_API_TOKEN = os.environ.get("CAMPAIGN_API_TOKEN", "")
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

def campaign_for_text(text):
    words = re.findall(r"[A-Za-z]+", (text or "").upper())
    for word in words:
        if word in CAMPAIGNS:
            return word, CAMPAIGNS[word]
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
    """Send the one-time Messenger private reply allowed for a Page comment."""
    if not PAGE_ACCESS_TOKEN:
        print(f"[DEMO private reply to comment {comment_id}] {text}")
        return {"demo": True}
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{comment_id}/private_replies"
    resp = requests.post(
        url,
        params={"access_token": PAGE_ACCESS_TOKEN},
        json={"message": text[:2000]},
        timeout=20,
    )
    if not resp.ok:
        print(f"[private reply error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    return resp.json()


def send_public_comment_reply(comment_id, text):
    """Publish a public reply under the triggering Facebook comment."""
    if not PAGE_ACCESS_TOKEN:
        print(f"[DEMO public reply to comment {comment_id}] {text}")
        return {"demo": True}
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{comment_id}/comments"
    resp = requests.post(
        url,
        params={"access_token": PAGE_ACCESS_TOKEN},
        data={"message": text[:2000]},
        timeout=20,
    )
    if not resp.ok:
        print(f"[public comment reply error] status={resp.status_code} body={resp.text[:1000]}")
    resp.raise_for_status()
    return resp.json()


def matching_keyword(text, keywords):
    """Match a registered word or phrase as a whole term, ignoring case."""
    candidate = (text or "").casefold()
    for raw_keyword in keywords or []:
        keyword = str(raw_keyword).strip()
        if not keyword:
            continue
        pattern = r"(?<!\w)" + re.escape(keyword.casefold()) + r"(?!\w)"
        if re.search(pattern, candidate):
            return keyword
    return None


def process_comment_action(event_id, event_type, action, comment_id, text):
    if not text or not claim_event(event_id, event_type):
        return None
    try:
        result = action(comment_id, text)
        complete_event(event_id)
        return result
    except Exception:
        release_event(event_id)
        raise


def handle_feed_change(change):
    """Match a comment only against keywords registered for its own post."""
    if change.get("field") != "feed":
        return None
    value = change.get("value", {}) or {}
    comment_id = str(value.get("comment_id") or "")
    post_id = str(value.get("post_id") or "")
    message = (value.get("message") or "").strip()
    from_id = str((value.get("from") or {}).get("id", ""))
    print(
        f"[feed] item={value.get('item')} verb={value.get('verb')} "
        f"post={post_id} comment={comment_id} from={from_id} "
        f"message={message[:80]!r} keys={sorted(value.keys())}"
    )
    if value.get("item") != "comment" or value.get("verb") != "add":
        return None
    if not comment_id or not post_id:
        print("[feed] ignored: missing comment_id or post_id")
        return None
    page_owner_id = str(PAGE_ID or post_id.split("_", 1)[0])
    if page_owner_id and from_id == page_owner_id:
        return None  # never respond to the Page's own comments

    campaign = get_campaign(post_id)
    if not campaign or not campaign.get("active", True):
        return None
    keyword = matching_keyword(message, campaign.get("keywords", []))
    if not keyword:
        return None

    results = {}
    public_reply = (campaign.get("public_reply") or "").strip()
    dm_text = (campaign.get("dm_text") or "").strip()

    # Track the public reply and private reply independently. If one API call
    # fails, Meta can retry that action without duplicating the successful one.
    errors = []
    if public_reply:
        try:
            results["public"] = process_comment_action(
                f"comment:{comment_id}:public",
                "comment_public_reply",
                send_public_comment_reply,
                comment_id,
                public_reply,
            )
        except Exception as exc:
            errors.append(f"public reply failed: {exc}")
    if dm_text:
        try:
            results["private"] = process_comment_action(
                f"comment:{comment_id}:private",
                "comment_private_reply",
                send_private_reply,
                comment_id,
                dm_text,
            )
        except Exception as exc:
            errors.append(f"private reply failed: {exc}")

    print(
        f"[campaign match] post={post_id} keyword={keyword!r} "
        f"comment={comment_id} actions={list(results.keys())}"
    )
    if errors:
        raise RuntimeError("; ".join(errors))
    return results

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

    keyword, dm_text = campaign_for_text(text)
    if keyword:
        return dm_text

    if low in ("menu", "get_started", "hi", "hello", "salaam", "salaamu caleykum", "start", "0"):
        # New flow Yasin asked for on 2026-10-28: welcome first, then
        # service buttons, then capture short info after a service tap.
        sessions[sender] = {"step": "menu", "qr": "services"}
        return welcome_text(lang)

    if low in service_topics():
        # A service button tap: give the short service answer, then
        # capture short info (name, then a short description).
        answer = service_answer(low, lang)
        topic = service_topics()[low]
        sessions[sender] = {"step": "awaiting_name", "topic": topic}
        if answer:
            return (
                f"{answer}\n\n"
                "To follow up on this, please send your name."
            )
        return "Please send your name so the team can follow up."

    if low == "other":
        sessions[sender] = {"step": "awaiting_name", "topic": "Other"}
        return "Please send your name and, next, a short description of what you need."

    if low in ("human", "qof", "shaqaale", "agent", "talk to human", "la hadal qof"):
        save_inquiry(sender, {"topic": "human_handover", "human_handover": True})
        sessions[sender] = {"step": "menu"}
        if lang == "so":
            return "Waad ku mahadsan tahay. Qof ka tirsan kooxda ayaa kula soo xiriiri doona. Fadlan magacaaga iyo waxaad u baahan tahay noo soo dir."
        return "Thank you. Someone from the team will reply to you here. Please send your name and what you need."

    if state.get("step") == "awaiting_name":
        state["name"] = text
        state["step"] = "awaiting_details"
        sessions[sender] = state
        if lang == "so":
            return "Mahadsanid. Hadda fadlan sharax waxaad u baahan tahay (koorso, adeeg, ama su'aal)."
        return "Thanks. Now please describe what you need (course, service, or question)."
    if state.get("step") == "awaiting_details":
        state["details"] = text
        save_inquiry(sender, state)
        sessions[sender] = {"step": "menu"}
        if lang == "so":
            return "Waad ku mahadsan tahay! Codsigaaga waa la diiwaangeliyay, kooxda ayaa kula soo xiriiri doonta."
        return "Thank you! Your request has been saved, and the team will get back to you."

    menu = KNOWLEDGE.get("menu", [])
    if low.isdigit() and 1 <= int(low) <= len(menu):
        choice = menu[int(low) - 1]
        action = choice.get("action", "")
        if action == "human":
            sessions[sender] = {"step": "awaiting_name"}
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


@app.route("/api/campaigns", methods=["POST"])
def create_or_update_campaign():
    """Muse/approved publisher registers the keywords and replies for one Page post."""
    if not CAMPAIGN_API_TOKEN:
        return jsonify({"error": "Campaign registration is not configured"}), 503
    supplied = request.headers.get("Authorization", "")
    expected = f"Bearer {CAMPAIGN_API_TOKEN}"
    if not secrets.compare_digest(supplied, expected):
        return jsonify({"error": "Unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    post_id = str(payload.get("post_id") or "").strip()
    keywords = payload.get("keywords")
    dm_text = str(payload.get("dm_text") or "").strip()
    public_reply = str(payload.get("public_reply") or "").strip()
    active = payload.get("active", True)

    if not post_id or len(post_id) > 160:
        return jsonify({"error": "post_id is required and must be 160 characters or fewer"}), 400
    if not isinstance(keywords, list) or not keywords or len(keywords) > 20:
        return jsonify({"error": "keywords must be a list containing 1 to 20 words or phrases"}), 400
    clean_keywords = []
    for item in keywords:
        keyword = str(item).strip()
        if not keyword or len(keyword) > 80:
            return jsonify({"error": "Each keyword must contain 1 to 80 characters"}), 400
        if keyword.casefold() not in {value.casefold() for value in clean_keywords}:
            clean_keywords.append(keyword)
    if not dm_text or len(dm_text) > 2000:
        return jsonify({"error": "dm_text is required and must be 2000 characters or fewer"}), 400
    if len(public_reply) > 2000:
        return jsonify({"error": "public_reply must be 2000 characters or fewer"}), 400
    if not isinstance(active, bool):
        return jsonify({"error": "active must be true or false"}), 400

    campaign = register_campaign(
        post_id=post_id,
        keywords=clean_keywords,
        dm_text=dm_text,
        public_reply=public_reply,
        active=active,
    )
    return jsonify({"status": "registered", "campaign": campaign}), 201


@app.route("/", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "channel": "messenger",
        "profile": BOT_PROFILE,
        "demo_mode": not bool(PAGE_ACCESS_TOKEN),
        "campaign_registration": bool(CAMPAIGN_API_TOKEN),
        "storage": storage_status(),
        "graph_api_version": GRAPH_API_VERSION,
    })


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
    data = request.get_json(silent=True) or {}
    # Messenger sends object=page for Page messages. Ignore anything else.
    if data.get("object") != "page":
        return jsonify({"status": "ignored"}), 200
    try:
        for entry in data.get("entry", []):
            print(f"[webhook] entry keys={sorted(entry.keys())}")
            for change in entry.get("changes", []):
                handle_feed_change(change)
            # Real conversations may arrive on the standby channel when the
            # Page Inbox is primary receiver; handle both, deduped by mid.
            events = list(entry.get("messaging", [])) + list(entry.get("standby", []))
            for event in events:
                sender = event.get("sender", {}).get("id", "")
                message = event.get("message", {})
                # Never reply to our own echo messages.
                if message.get("is_echo"):
                    continue
                mid = str(message.get("mid") or "")
                if event.get("postback"):
                    text = event["postback"].get("payload", "")
                elif message.get("quick_reply"):
                    text = message["quick_reply"].get("payload", "")
                else:
                    text = message.get("text", "")
                event_id = f"messenger:{mid}" if mid and sender and text else ""
                if event_id and not claim_event(event_id, "messenger_message"):
                    continue
                if sender and text:
                    try:
                        print(f"[webhook] message from={sender} text={text[:80]!r}")
                        reply = handle_message(sender, text)
                        send_messenger(sender, reply)
                        if event_id:
                            complete_event(event_id)
                    except Exception:
                        if event_id:
                            release_event(event_id)
                        raise
    except Exception as exc:
        print(f"[webhook error] {exc}")
        # Return a retryable response when an action fails. Successfully
        # completed sub-actions remain deduplicated in the database.
        return jsonify({"status": "error"}), 500
    return jsonify({"status": "received"}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    print(f"Messenger bot profile: {BOT_PROFILE} | Demo mode: {not bool(PAGE_ACCESS_TOKEN)}")
    app.run(host="0.0.0.0", port=port)
