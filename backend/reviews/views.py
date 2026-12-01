
import csv
import io
import json
import os
import re
import threading
import urllib.request
import logging

from collections import Counter
from datetime import date

from django.conf import settings
from django.db import connection, transaction, close_old_connections
from django.http import HttpResponse
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Review, ReviewLabel


logger = logging.getLogger(__name__)


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@api_view(["GET"])
def health(request):
    connection.ensure_connection()
    return Response({
        "status": "ok",
        "llm_configured": settings.LLM_CONFIGURED
    })


# --------------------------------------------------
# OPTIONAL LLM PROVIDER
# --------------------------------------------------

def _provider():
    if os.getenv("OPENAI_API_KEY"):
        return (
            os.getenv("OPENAI_API_KEY"),
            os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
            os.getenv("LLM_MODEL", "gpt-4o-mini")
        )

    if os.getenv("GROQ_API_KEY"):
        return (
            os.getenv("GROQ_API_KEY"),
            "https://api.groq.com/openai/v1",
            os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
        )

    if os.getenv("GEMINI_API_KEY"):
        return (
            os.getenv("GEMINI_API_KEY"),
            "https://generativelanguage.googleapis.com/v1beta/openai",
            os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
        )

    return None


# --------------------------------------------------
# SENTIMENT DETECTION
# --------------------------------------------------

POSITIVE_WORDS = [
    "great", "good", "excellent", "love", "amazing",
    "perfect", "delicious", "quick", "fast", "friendly",
    "helpful", "polite", "fresh", "smooth", "easy",
    "wonderful", "brilliant", "thank", "resolved"
]

NEGATIVE_WORDS = [
    "bad", "worst", "late", "delay", "delayed", "cold",
    "stale", "rude", "missing", "wrong", "broken",
    "crashed", "expensive", "overpriced", "leak",
    "spilled", "disappointed", "unacceptable", "pathetic",
    "refund", "failed", "problem", "issue", "slow",
    "difficult", "empty", "damaged", "unhelpful"
]


def _sentiment(text):
    text = text.lower()

    positive = sum(
        1 for word in POSITIVE_WORDS
        if re.search(r"\b" + re.escape(word) + r"\b", text)
    )

    negative = sum(
        1 for word in NEGATIVE_WORDS
        if re.search(r"\b" + re.escape(word) + r"\b", text)
    )

    if positive > negative:
        return "positive"

    if negative > positive:
        return "negative"

    return "neutral"


# --------------------------------------------------
# RULE-BASED FALLBACK CLASSIFICATION
# --------------------------------------------------

def _fallback(text):
    text = str(text or "").lower()

    if not re.search(r"[a-z]{2}", text):
        return [{
            "theme": "NONE",
            "sub_theme": "NONE",
            "sentiment": "neutral"
        }]

    rules = [
        ("Delivery", "Delivery Time", [
            "late", "delay", "delayed", "waiting",
            "arrived", "minutes", "mins", "hours",
            "hour", "delivery", "eta", "arriving",
            "tracker", "tracking", "quickest delivery",
            "express delivery", "delivered"
        ]),
        ("Delivery", "Rider Behaviour", [
            "rider", "delivery partner", "delivery guy",
            "delivery executive", "courier", "driver",
            "tip before", "rude", "polite", "smoking"
        ]),
        ("Food Quality", "Taste", [
            "taste", "tasty", "bland", "delicious",
            "flavour", "flavor", "spicy", "salty",
            "oily", "tasteless", "burnt", "sour"
        ]),
        ("Food Quality", "Temperature", [
            "cold", "hot", "warm", "stale",
            "fresh", "melted", "rubbery"
        ]),
        ("Food Quality", "Portion Size", [
            "portion", "quantity", "small size",
            "large size", "half the box", "half rice",
            "pieces", "tiny", "sample size",
            "generous portions", "less quantity"
        ]),
        ("Order Accuracy", "Missing Items", [
            "missing", "not received", "never in",
            "not in the bag", "half the order",
            "drinks were missing", "sides were not packed"
        ]),
        ("Order Accuracy", "Wrong Order", [
            "wrong item", "wrong order", "incorrect",
            "different dish", "sent a small",
            "customisations", "customizations"
        ]),
        ("Packaging", "Packaging Quality", [
            "packaging", "leak", "leaked", "spill",
            "spilled", "container", "sealed", "bag",
            "plastic box", "box was crushed",
            "eco-friendly packaging"
        ]),
        ("Customer Support", "Refunds", [
            "refund", "money back", "cashback",
            "wallet balance", "refund credited"
        ]),
        ("Customer Support", "Support Responsiveness", [
            "support", "customer care", "agent",
            "response", "help", "complaint",
            "chatbot", "apology", "ticket"
        ]),
        ("App Experience", "Payments", [
            "payment", "paid", "upi", "card",
            "transaction", "checkout", "processing",
            "wallet", "cashback"
        ]),
        ("App Experience", "Search & Navigation", [
            "search", "browse", "navigation",
            "find anything", "dish name",
            "help section", "menu layout"
        ]),
        ("App Experience", "App Reliability", [
            "crash", "crashed", "crashes",
            "closes on its own", "bug", "bugs",
            "cart keeps emptying", "app runs smoothly",
            "app experience", "app closes"
        ]),
        ("Pricing & Offers", "Offers", [
            "offer", "coupon", "promo",
            "discount", "expired", "cashback"
        ]),
        ("Pricing & Offers", "Fees & Pricing", [
            "price", "expensive", "cheap", "fee",
            "fees", "charge", "cost", "overpriced",
            "hidden charges", "bill", "gst"
        ])
    ]

    found = []
    sentences = re.split(r"[.!?;]+", text)

    for theme, sub_theme, keywords in rules:
        relevant_sentences = [
            sentence for sentence in sentences
            if any(keyword in sentence for keyword in keywords)
        ]

        if not relevant_sentences:
            continue

        evidence = " ".join(relevant_sentences)

        found.append({
            "theme": theme,
            "sub_theme": sub_theme,
            "sentiment": _sentiment(evidence)
        })

    if not found:
        return [{
            "theme": "NONE",
            "sub_theme": "NONE",
            "sentiment": "neutral"
        }]

    unique = {}

    for label in found:
        key = (label["theme"], label["sub_theme"])
        unique[key] = label

    return list(unique.values())


# --------------------------------------------------
# LLM CLASSIFICATION
# --------------------------------------------------

def _llm_labels(rows):
    provider = _provider()

    if not provider:
        logger.warning("No LLM provider configured.")
        return None

    key, url, model = provider

    prompt = {
        "task": (
            "Analyze every customer review independently. "
            "Discover topics dynamically from the actual review text. "
            "Do not use a fixed or predefined list of themes. "
            "Create meaningful theme and sub_theme names based on "
            "what customers discuss. A review may have multiple "
            "distinct themes. Use NONE only when no meaningful topic "
            "can be identified. Sentiment must be aspect-specific "
            "and must be positive, negative, or neutral. "
            "Return valid JSON with a results array. Each result "
            "must contain review_id and labels. Each label must "
            "contain theme, sub_theme, and sentiment."
        ),
        "reviews": rows
    }

    try:
        payload = json.dumps({
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a careful customer review analyst. "
                        "Discover topics from the provided reviews. "
                        "Return valid JSON only."
                    )
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        prompt,
                        ensure_ascii=False
                    )
                }
            ]
        }).encode("utf-8")

        request = urllib.request.Request(
            url.rstrip("/") + "/chat/completions",
            data=payload,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json"
            }
        )

        with urllib.request.urlopen(
            request,
            timeout=60
        ) as response:
            data = json.loads(response.read())

        content = data["choices"][0]["message"]["content"]

        # Handle models that wrap JSON in Markdown fences.
        content = re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            content.strip()
        )

        parsed = json.loads(content)

        results = parsed.get("results", [])

        return {
            item["review_id"]: item.get("labels", [])
            for item in results
            if "review_id" in item
        }

    except Exception:
        logger.exception("LLM classification failed.")
        return None


# --------------------------------------------------
# CLASSIFY REVIEWS
# --------------------------------------------------

def _classify_all():
    close_old_connections()

    try:
        reviews = list(
            Review.objects.all().values(
                "id", "review_id", "review_text"
            )
        )

        logger.info(
            "Starting classification for %s reviews.",
            len(reviews)
        )

        for start in range(0, len(reviews), 10):
            batch = reviews[start:start + 10]

            llm = _llm_labels([
                {
                    "review_id": review["review_id"],
                    "text": review["review_text"]
                }
                for review in batch
            ])

            with transaction.atomic():
                for review in batch:
                    llm_labels = (llm or {}).get(
                        review["review_id"]
                    )

                    labels = (
                        llm_labels
                        if llm_labels
                        else _fallback(review["review_text"])
                    )

                    ReviewLabel.objects.filter(
                        review_id=review["id"]
                    ).delete()

                    if not labels:
                        labels = [{
                            "theme": "NONE",
                            "sub_theme": "NONE",
                            "sentiment": "neutral"
                        }]

                    for label in labels:
                        theme = str(
                            label.get("theme", "NONE")
                        )[:120].strip() or "NONE"

                        sub_theme = str(
                            label.get("sub_theme", "NONE")
                        )[:120].strip() or "NONE"

                        sentiment = str(
                            label.get("sentiment", "neutral")
                        ).lower()

                        if sentiment not in (
                            "positive", "negative", "neutral"
                        ):
                            sentiment = "neutral"

                        ReviewLabel.objects.create(
                            review_id=review["id"],
                            theme=theme,
                            sub_theme=sub_theme,
                            sentiment=sentiment,
                            confidence=(
                                0.8 if llm_labels else 0.35
                            )
                        )

            logger.info(
                "Classified reviews %s to %s.",
                start + 1,
                start + len(batch)
            )

        logger.info("Review classification completed.")

    except Exception:
        logger.exception("Review classification failed.")

    finally:
        close_old_connections()


# --------------------------------------------------
# IMPORT CSV
# --------------------------------------------------

@api_view(["POST"])
def import_reviews(request):
    upload = request.FILES.get("file")

    if not upload:
        return Response(
            {"error": "Upload CSV in multipart field 'file'."},
            status=400
        )

    try:
        content = upload.read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(content))

        required = {
            "review_id", "date", "city",
            "platform", "rating", "review_text"
        }

        if not required.issubset(set(reader.fieldnames or [])):
            return Response(
                {"error": "CSV missing required columns."},
                status=400
            )

        rows = list(reader)

        if len(rows) > 1000:
            return Response(
                {"error": "Maximum 1,000 reviews per import."},
                status=400
            )

        with transaction.atomic():
            for row in rows:
                Review.objects.update_or_create(
                    review_id=row["review_id"],
                    defaults={
                        "date": date.fromisoformat(row["date"]),
                        "city": row["city"],
                        "platform": row["platform"],
                        "rating": int(row["rating"]),
                        "review_text": row["review_text"]
                    }
                )

        threading.Thread(
            target=_classify_all,
            daemon=True
        ).start()

        return Response({
            "imported": len(rows),
            "status": "processing",
            "llm_configured": settings.LLM_CONFIGURED
        }, status=202)

    except Exception as exc:
        logger.exception("CSV import failed.")
        return Response(
            {"error": str(exc)},
            status=400
        )


# --------------------------------------------------
# EXPORT LABELS CSV
# --------------------------------------------------

@api_view(["GET"])
def export_labels(request):
    if (
        Review.objects.exists()
        and ReviewLabel.objects.count() == 0
    ):
        return Response(
            {"status": "processing"},
            status=202
        )

    if Review.objects.filter(labels__isnull=True).exists():
        return Response(
            {"status": "processing"},
            status=202
        )

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        'attachment; filename="labels.csv"'
    )

    writer = csv.writer(response)

    writer.writerow([
        "review_id", "theme", "sub_theme", "sentiment"
    ])

    labels = ReviewLabel.objects.select_related(
        "review"
    ).order_by(
        "review__review_id", "theme", "sub_theme"
    )

    for label in labels:
        writer.writerow([
            label.review.review_id,
            label.theme,
            label.sub_theme,
            label.sentiment
        ])

    return response


# --------------------------------------------------
# DASHBOARD
# --------------------------------------------------

@api_view(["GET"])
def dashboard(request):
    queryset = Review.objects.all()

    for field in ("city", "platform", "month", "rating"):
        value = request.query_params.get(field)

        if value:
            if field == "month":
                queryset = queryset.filter(
                    date__startswith=value
                )
            else:
                queryset = queryset.filter(
                    **{field: value}
                )

    labels = ReviewLabel.objects.filter(
        review__in=queryset
    ).select_related("review")

    themes = {}

    for label in labels:
        theme = themes.setdefault(
            label.theme,
            {
                "theme": label.theme,
                "count": 0,
                "positive": 0,
                "negative": 0,
                "neutral": 0,
                "sub_themes": {},
                "reviews": []
            }
        )

        theme["count"] += 1
        theme[label.sentiment] += 1

        sub = theme["sub_themes"].setdefault(
            label.sub_theme,
            {
                "name": label.sub_theme,
                "count": 0,
                "positive": 0,
                "negative": 0
            }
        )

        sub["count"] += 1

        if label.sentiment in ("positive", "negative"):
            sub[label.sentiment] += 1

        theme["reviews"].append({
            "review_id": label.review.review_id,
            "date": str(label.review.date),
            "city": label.review.city,
            "platform": label.review.platform,
            "rating": label.review.rating,
            "text": label.review.review_text,
            "sub_theme": label.sub_theme,
            "sentiment": label.sentiment
        })

    trends = {}

    for review in queryset.order_by("date"):
        month = review.date.strftime("%Y-%m")
        trends[month] = trends.get(month, 0) + 1

    return Response({
        "total_reviews": queryset.count(),
        "labeled_reviews": labels.values(
            "review_id"
        ).distinct().count(),
        "themes": sorted(
            themes.values(),
            key=lambda item: -item["count"]
        ),
        "trends": [
            {"month": month, "count": count}
            for month, count in sorted(trends.items())
        ],
        "llm_configured": settings.LLM_CONFIGURED
    })


# --------------------------------------------------
# ASK THE DATA
# --------------------------------------------------

@api_view(["POST"])
def ask(request):
    question = str(
        request.data.get("question", "")
    ).lower()

    if not question.strip():
        return Response(
            {"error": "question is required"},
            status=400
        )

    queryset = Review.objects.all()

    city = re.search(
        r"\b(pune|delhi|mumbai|hyderabad|bengaluru|bangalore|chennai)\b",
        question
    )

    if city:
        city_name = city.group(1)

        if city_name == "bangalore":
            city_name = "bengaluru"

        queryset = queryset.filter(
            city__iexact=city_name
        )

    labels = ReviewLabel.objects.filter(
        review__in=queryset
    )

    if "negative" in question:
        labels = labels.filter(sentiment="negative")

    elif "positive" in question:
        labels = labels.filter(sentiment="positive")

    counts = Counter(
        labels.values_list("theme", flat=True)
    )

    if not counts:
        answer = (
            "The imported reviews do not contain enough "
            "labeled evidence to answer that question."
        )
    else:
        top_theme, top_count = counts.most_common(1)[0]

        matching_count = labels.values(
            "review_id"
        ).distinct().count()

        answer = (
            f"Among {matching_count} matching review-theme labels, "
            f"{top_theme} is the most frequent topic "
            f"({top_count} mentions)."
        )

    evidence_ids = list(
        labels.values_list(
            "review__review_id",
            flat=True
        ).distinct()[:20]
    )

    return Response({
        "answer": answer,
        "evidence_review_ids": evidence_ids
    })
