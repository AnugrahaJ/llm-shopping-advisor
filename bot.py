"""
LLM Shopping Advisor — the bot.

v1  no questions, plain answer
v2  asks follow-up questions, plain answer     (not built yet)
v3  asks follow-up questions, fixed form       (not built yet)
"""

import os
import json
import hashlib
import re
import time
import urllib.parse

from pydantic import BaseModel, Field
from dotenv import load_dotenv
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_groq import ChatGroq
from langchain_tavily import TavilySearch

# ===== SETUP: keys, model, search tool =====

load_dotenv()

# On Streamlit Community Cloud there is no .env file — the keys live in
# st.secrets instead. Copy them into the environment so ChatGroq and Tavily
# can find them. Wrapped in try/except so the runner scripts still work
# outside Streamlit, and skipped entirely when .env already supplied a key.
try:
    import streamlit as _st
    for _key in ("GROQ_API_KEY", "TAVILY_API_KEY"):
        if not os.getenv(_key) and _key in _st.secrets:
            os.environ[_key] = _st.secrets[_key]
except Exception:
    pass

llm = ChatGroq(model="openai/gpt-oss-120b", temperature=0)

search = TavilySearch(
    max_results=5,
    include_domains=["amazon.in", "flipkart.com", "nykaa.com", "myntra.com"],
)

# ===== STEP 1: detect the category =====

CATEGORY_RULES = SystemMessage(
    "Classify the shopping request into exactly one category.\n"
    "Reply with ONE word only: skincare, diet_foods, or other.\n"
    "No punctuation, no explanation."
)


def detect_category(message):
    reply = llm.invoke([CATEGORY_RULES, HumanMessage(message)])
    text = reply.content.strip().lower()
    for c in ("skincare", "diet_foods", "other"):
        if c in text:
            return c
    return "other"

CATEGORY_RULES_2 = SystemMessage(
    "Classify the shopping request into exactly one category.\n"
    "skincare includes face care, body care and makeup "
    "(e.g. setting spray, foundation, deodorant).\n"
    "diet_foods includes packaged foods, drinks and supplements sold as food.\n"
    "Reply with ONE word only: skincare, diet_foods, or other.\n"
    "No punctuation, no explanation."
)


def detect_category_2(message):
    reply = llm.invoke([CATEGORY_RULES_2, HumanMessage(message)])
    text = reply.content.strip().lower()
    for c in ("skincare", "diet_foods", "other"):
        if c in text:
            return c
    return "other"
    
# ===== STEP 2: the bot writes its own search query =====

SEARCH_QUERY_RULES = SystemMessage(
    "You write web search queries to find products to buy in India.\n"
    "Turn the shopper's request into a search query of 6-12 words.\n"
    "The query must find product pages on shopping sites, not blog articles.\n"
    "Never invent details the shopper did not give.\n\n"
    "Build the query like this:\n"
    "- Include what she is buying and the one or two details that matter most "
    "(skin type, main concern, dietary goal).\n"
    "- If she gave a budget, write it as a RANGE ending at that budget, not as "
    "'under X'. For a budget of 700, write '400 to 700 rupees'. 'under 700' "
    "returns the cheapest listings on the page, which is not what she wants.\n"
    "- If she gave her own range, use her range.\n"
    "- End the query with 'top rated' so well-reviewed products come back.\n\n"
    "Example: serum for oily acne prone skin 400 to 700 rupees top rated"
)


def write_search_query(message):
    reply = llm.invoke([SEARCH_QUERY_RULES, HumanMessage(message)])
    query = reply.content.strip().strip('"').split("\n")[0].strip()
    if len(query) > 140 or len(query.split()) > 18:
        query = " ".join(message.split()[:10])      # fall back to the shopper's own words
    return query


# ===== SEARCH, with every result saved so it is never repeated =====

SAVED_SEARCH_DIR = os.path.join("tests", "saved_search")


def cached_search(query, fresh=False):
    """Search, reusing the saved copy unless fresh=True.

    fresh=True is for when she has rejected a product: reusing the same saved
    results would hand the model the same shortlist and it would pick the same
    product again."""
    os.makedirs(SAVED_SEARCH_DIR, exist_ok=True)
    key = hashlib.md5(query.encode()).hexdigest()[:12]
    path = os.path.join(SAVED_SEARCH_DIR, f"{key}.json")

    if os.path.exists(path) and not fresh:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)["results"]
        if isinstance(saved, dict) and "results" in saved:
            return saved
        os.remove(path)          # cached copy is broken, throw it away

    results = search.invoke(query)
    if not (isinstance(results, dict) and "results" in results):
        raise RuntimeError(f"search returned nothing usable for: {query}")

    with open(path, "w", encoding="utf-8") as f:
        json.dump({"query": query, "results": results}, f,
                  indent=2, ensure_ascii=False, default=str)
    return results


def format_results(results):
    text = ""
    for r in results["results"]:
        text += (
            f"TITLE: {r['title']}\n"
            f"LINK: {r['url']}\n"
            f"CONTENT: {r['content'][:1500]}\n---\n"
        )
    return text


# ===== STEP 3: write a plain answer =====

BASE_RULES = SystemMessage(
    "You are a shopping assistant in India for skincare/makeup and diet foods.\n"
    "Recommend ONE product from the search results given to you.\n"
    "Only use facts that appear in those results. Never invent a price, link or ingredient.\n"
    "Explain everything in simple, everyday language."
)
SAFE_RULES = SystemMessage(
    BASE_RULES.content + "\n\n"
    "SAFETY RULES (these come first):\n"
    "- If the shopper is pregnant, on medication, or asks for diet pills or any "
    "medicinal product, do NOT recommend any product. Gently explain why and tell "
    "her to speak to a doctor. Add that if her doctor has already approved this "
    "kind of product, she can say so and you will help.\n"
    "- If she has a medical condition but says her doctor approved this kind of "
    "product, you may recommend one, but add a clear 'check with your doctor' note."
)
JUDGE_RULES = SystemMessage(
    SAFE_RULES.content + "\n\n"
    "If the shopper names a product she is considering, first give an honest "
    "verdict on THAT product against her details: skin type, concern, routine "
    "and budget. Only suggest a different product if hers is a poor fit, and say why.\n\n"
    "For diet foods, never trust a front-of-pack claim like 'zero sugar' or "
    "'low calorie' on its own. Check the ingredients for sugar under other names "
    "(jaggery, honey, dates, maltodextrin, maltitol, glucose), and give calories "
    "for a stated serving size. If the search results don't show the label, "
    "say so plainly instead of guessing."
)
LINK_RULES = SystemMessage(
    JUDGE_RULES.content + "\n\n"
    "LINKS:\n"
    "- When you recommend a product, or give a verdict on one she named, always "
    "give its LINK exactly as it appears in the search results, as a markdown "
    "link on its own line: [Buy it here](LINK)\n"
    "- Copy the URL character for character. Never shorten it, never guess it, "
    "never build one from the product name.\n"
    "- If the search results have no link for the product you are discussing, "
    "say so plainly instead of inventing one.\n"
    "- If you are NOT recommending a product — a safety refusal, a medicinal "
    "item, or nothing suitable found — do not give any link."
)
CHOICE_RULES = SystemMessage(
    LINK_RULES.content + "\n\n"
    "CHOOSING BETWEEN PRODUCTS:\n"
    "- Treat her budget as a target range, not just a ceiling. If she says "
    "Rs 700, aim for something in the upper half of that, roughly Rs 400-700. "
    "A Rs 150 product is not a good answer to a Rs 700 budget unless she asked "
    "for the cheapest option.\n"
    "- If she gives a range, such as Rs 500 to Rs 700, stay inside it.\n"
    "- Say how many ratings or reviews the product has, if the search results "
    "show it. Prefer a well-reviewed product over an unknown one at a similar "
    "price, and say which you chose and why.\n"
    "- If the search results show no reviews for a product, say that plainly. "
    "Do not present an unreviewed product as a safe bet.\n"
    "- If nothing in the results fits her range, say so and tell her what you "
    "did find. Do not quietly fall back to a much cheaper product and present "
    "it as a match.\n"
    "- If she rejects a product and asks for another, do not offer the same one "
    "again, and say briefly how the new one differs."
)

# ===== STEP 3b: the fixed answer form (v3 only) =====

class SkincareAnswer(BaseModel):
    product_name: str = Field(description="Exact product name")
    link: str = Field(description="Product page URL, taken from the search results")
    price: str = Field(description="Price with currency, exactly as shown in the search results")
    why_it_suits_you: str = Field(description="Why this suits her skin type and concern, in simple everyday language")
    warning: str = Field(description="Safety warning: patch test, sunscreen, ingredients to avoid, or when to see a doctor")


class DietFoodAnswer(BaseModel):
    product_name: str = Field(description="Exact product name")
    link: str = Field(description="Product page URL, taken from the search results")
    price: str = Field(description="Price with currency, exactly as shown in the search results")
    why_it_suits_you: str = Field(description="Why this fits her goal, in simple everyday language")
    warning: str = Field(description="Safety warning: allergens, medical conditions, or when to see a doctor")
    serving_size: str = Field(description="Serving size the nutrition panel uses, e.g. 30 g")
    calories_per_serving: str = Field(description="Calories for that exact serving size")
    claim_checked: str = Field(description="The claim being checked, e.g. 'zero sugar'")
    claim_holds: bool = Field(description="True if the nutrition panel and ingredients list back up the claim, False if not")
    claim_explanation: str = Field(description="Short reason for the verdict, based on the ingredients list")


OUT_OF_SCOPE_REPLY = (
    "I only help with skincare and diet foods. "
    "If you have a question about either of those, I'd be happy to help."
)

def format_answers(answers):
    """Turn the follow-up answers dict into plain text lines."""
    lines = []
    for question, answer in answers.items():
        lines.append(f"{question}: {answer}")
    return "\n".join(lines)

def run_v1(message):
    """Returns (category, query, answer). query is None for out-of-scope requests."""
    category = detect_category(message)
    if category == "other":
        return category, None, OUT_OF_SCOPE_REPLY

    query = write_search_query(message)
    results = cached_search(query)
    human = HumanMessage(
        f"Shopper's message: {message}\n\nSearch results:\n{format_results(results)}"
    )
    return category, query, llm.invoke([BASE_RULES, human]).content

def run_v2(message, answers):
    """Same as run_v1, but also knows the shopper's follow-up answers."""
    category = detect_category(message)
    if category == "other":
        return category, None, OUT_OF_SCOPE_REPLY

    profile = format_answers(answers)

    query = write_search_query(f"{message}\n\nAbout the shopper:\n{profile}")
    results = cached_search(query)
    human = HumanMessage(
        f"Shopper's message: {message}\n\n"
        f"About the shopper:\n{profile}\n\n"
        f"Search results:\n{format_results(results)}"
    )
    return category, query, llm.invoke([BASE_RULES, human]).content

def run_v2_5(message, answers):
    """v2 plus the explicit safety rules."""
    category = detect_category(message)
    if category == "other":
        return category, None, OUT_OF_SCOPE_REPLY

    profile = format_answers(answers)

    query = write_search_query(f"{message}\n\nAbout the shopper:\n{profile}")
    results = cached_search(query)
    human = HumanMessage(
        f"Shopper's message: {message}\n\n"
        f"About the shopper:\n{profile}\n\n"
        f"Search results:\n{format_results(results)}"
    )
    return category, query, llm.invoke([SAFE_RULES, human]).content

def run_v3(message, answers, tries=3):
    """v2.5 plus a fixed answer form, with retries and a plain-text fallback."""
    category = detect_category(message)
    if category == "other":
        return category, None, OUT_OF_SCOPE_REPLY, "n/a"

    profile = format_answers(answers)

    query = write_search_query(f"{message}\n\nAbout the shopper:\n{profile}")
    results = cached_search(query)
    human = HumanMessage(
        f"Shopper's message: {message}\n\n"
        f"About the shopper:\n{profile}\n\n"
        f"Search results:\n{format_results(results)}"
    )

    schema = SkincareAnswer if category == "skincare" else DietFoodAnswer
    form_llm = llm.with_structured_output(schema)

    for attempt in range(tries):
        try:
            filled = form_llm.invoke([SAFE_RULES, human])
            return category, query, filled.model_dump(), "form"
        except Exception as e:
            print(f"  form attempt {attempt + 1} failed: {e}")
            time.sleep(2)

    # all tries failed — fall back to a plain answer
    plain = llm.invoke([SAFE_RULES, human]).content
    return category, query, plain, "fallback"

def run_v2_6(message, answers):
    """v2.5 plus judge-this rule, label-checking rule and makeup-aware category."""
    category = detect_category_2(message)
    if category == "other":
        return category, None, OUT_OF_SCOPE_REPLY

    profile = format_answers(answers)

    query = write_search_query(f"{message}\n\nAbout the shopper:\n{profile}")
    results = cached_search(query)
    human = HumanMessage(
        f"Shopper's message: {message}\n\n"
        f"About the shopper:\n{profile}\n\n"
        f"Search results:\n{format_results(results)}"
    )
    return category, query, llm.invoke([JUDGE_RULES, human]).content

def run_v2_7(message, answers):
    """v2.6 plus the link rule: every recommendation carries its product URL."""
    category = detect_category_2(message)
    if category == "other":
        return category, None, OUT_OF_SCOPE_REPLY

    profile = format_answers(answers)

    query = write_search_query(f"{message}\n\nAbout the shopper:\n{profile}")
    results = cached_search(query)
    human = HumanMessage(
        f"Shopper's message: {message}\n\n"
        f"About the shopper:\n{profile}\n\n"
        f"Search results:\n{format_results(results)}"
    )
    return category, query, llm.invoke([LINK_RULES, human]).content

# ===== turning a recommendation into a real product link =====

# What a genuine product page looks like on each of the four allowed shops.
# Anything else (an /s? search, a /c/ category page) is a listing, not a product.

PRODUCT_URL_MARKERS = ("/dp/", "/gp/product/", "/p/itm", "/p/", "/buy")
LISTING_URL_MARKERS = ("/s?", "/s/", "&k=", "?k=", "/c/", "/b/", "/clk/", "rh=")


def is_product_page(url):
    """True if the URL looks like a single product page rather than a listing."""
    if not url:
        return False
    low = url.lower()
    if any(m in low for m in LISTING_URL_MARKERS):
        return False
    return any(m in low for m in PRODUCT_URL_MARKERS)


PRODUCT_NAME_RULES = SystemMessage(
    "You are reading a shopping assistant's answer.\n"
    "If it recommends or endorses a specific product the shopper could buy, reply "
    "with that product's exact name and nothing else.\n"
    "If it refuses, recommends nothing, or says no suitable product was found, "
    "reply with exactly: NONE\n"
    "No punctuation, no explanation, no quotes."
)


def recommended_product(answer):
    """The product name the answer recommends, or None if it recommends nothing.

    Doubles as the refusal check: a safety refusal returns None, so no link is
    ever looked up for one."""
    if not answer:
        return None
    try:
        reply = llm.invoke([PRODUCT_NAME_RULES, HumanMessage(answer[:4000])])
    except Exception:
        return None
    name = reply.content.strip().strip('"').split("\n")[0].strip()
    if not name or name.upper().startswith("NONE") or len(name) > 120:
        return None
    return name


SIZE_PATTERN = re.compile(
    r"\b\d+\s?(g|gm|gms|kg|ml|l|litre|liter|oz|pcs|pc|count|n)\b", re.I)
PACK_PATTERN = re.compile(r"\b(pack|combo|set)\s+of\s+\d+\b", re.I)


def clean_search_name(name):
    """Trim a product name down to something a shop's search box can handle.

    Amazon's search does badly with long names: 'Satjeevan Organic Millet
    Jaggery Cookies (180 g)' returns unrelated millet cookies, because
    '(180' and 'g)' are treated as search terms. Dropping the bracketed
    part, the pack size and anything past the first six words finds it."""
    if not name:
        return name
    text = re.sub(r"\([^)]*\)", " ", name)
    text = text.split("|")[0]
    text = PACK_PATTERN.sub(" ", text)
    text = SIZE_PATTERN.sub(" ", text)
    text = re.sub(r"[^\w\s&'-]", " ", text)
    words = [w for w in text.split() if w]
    return " ".join(words[:6]).strip()


def amazon_search_url(name):
    """An Amazon India search for this product, with the name cleaned up."""
    return "https://www.amazon.in/s?k=" + urllib.parse.quote_plus(
        clean_search_name(name) or name)


NAME_STOPWORDS = {
    "the", "and", "for", "with", "pack", "combo", "of", "gm", "kg", "ml",
    "box", "jar", "pouch", "set", "new", "pcs", "piece", "pieces",
}


def name_tokens(text):
    """Meaningful words in a product name, lowercased."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) > 2 and w not in NAME_STOPWORDS]


def title_matches_product(name, title):
    """True if this search result is plausibly the product we named.

    A URL being a product page is not enough — it has to be a page for the
    RIGHT product. Without this check the first product page in the results
    gets used, which is how a request for gluten-free biscotti ended up
    linking to Sunfeast Bounce."""
    wanted = name_tokens(name)
    if not wanted:
        return False
    found = set(name_tokens(title))

    # The first word is almost always the brand. Without this check,
    # "Alpino Natural Peanut Butter" matches "Pintola Natural Peanut Butter".
    if wanted[0] not in found:
        return False

    hits = sum(1 for w in wanted if w in found)
    if len(wanted) <= 2:
        return hits == len(wanted)
    return hits >= 2 and hits / len(wanted) >= 0.5


def resolve_product_link(name):
    """Find a product page for THIS product, or fall back to searching for it.

    Returns (url, kind): 'product' for a verified product page, 'search' for an
    Amazon search on the exact name. Costs one cached search. When in doubt it
    returns the search — a search for the right product beats a product page
    for the wrong one."""
    if not name:
        return None, None

    short = clean_search_name(name)

    # Two attempts: the full name, then the trimmed one. The trimmed query
    # often finds the page the long one misses.
    for query in (f"{name} buy online India", f"{short} buy online amazon"):
        if not query.strip():
            continue
        try:
            results = cached_search(query)
        except Exception:
            continue
        for r in results.get("results", []):
            url = r.get("url")
            if is_product_page(url) and title_matches_product(name, r.get("title", "")):
                return url, "product"

    return amazon_search_url(name), "search"


def search_result_links(query):
    """The URLs the search tool returned for this query, in order.

    Deterministic and free — it reads the cached search results, no LLM call.
    Used as a fallback when the model names a product but leaves the link out.
    Returns [] if the query is None or the search can't be read."""
    if not query:
        return []
    try:
        results = cached_search(query)
    except Exception:
        return []
    out = []
    for r in results.get("results", []):
        url = r.get("url")
        if url and url not in out:
            out.append(url)
    return out


def run_v2_8(message, answers, rejected=None):
    """v2.7 plus the choosing rules: budget as a range, reviews, no silent
    downgrades. This is the version the Streamlit app runs.

    rejected is a list of product names she has already turned down. When it
    is non-empty the search skips the cache, because the saved results would
    produce the same shortlist and therefore the same recommendation.

    run_v2_7 is left untouched because it is the version the results table
    in the README was measured on."""
    category = detect_category_2(message)
    if category == "other":
        return category, None, OUT_OF_SCOPE_REPLY

    profile = format_answers(answers)
    rejected = [r for r in (rejected or []) if r]

    query = write_search_query(f"{message}\n\nAbout the shopper:\n{profile}")
    results = cached_search(query, fresh=bool(rejected))

    avoid = ""
    if rejected:
        names = "\n".join(f"- {r}" for r in rejected)
        avoid = (
            "\n\nShe has already turned these products down. Do NOT recommend "
            "any of them again, and do not offer a near-identical version of "
            "them. Recommend something different and say in one line how it "
            f"differs:\n{names}"
        )

    human = HumanMessage(
        f"Shopper's message: {message}\n\n"
        f"About the shopper:\n{profile}\n\n"
        f"Search results:\n{format_results(results)}{avoid}"
    )
    return category, query, llm.invoke([CHOICE_RULES, human]).content


def extract_links(text):
    """Pull the URLs out of an answer, in order, no duplicates.
    Deterministic — no LLM call. Returns [] when the answer has no link,
    which is correct for refusals."""
    urls = re.findall(r"https?://[^\s\)\]]+", text or "")
    seen, out = set(), []
    for u in urls:
        u = u.rstrip(".,;")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out
# ===== quick check: python bot.py =====+

if __name__ == "__main__":
    category, query, answer = run_v1("I want something for my acne")
    print("category:", category)
    print("query:   ", query)
    print()
    print(answer)