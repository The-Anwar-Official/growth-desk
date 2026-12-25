"""Transparent rule-based lead scoring. No AI, no black box:
every point comes with a human-readable reason."""
import datetime as dt
import json

SERVICES = ["Web Development", "UI/UX", "SEO", "GEO/AEO",
            "Google Business Profile", "Social Media"]
SOURCES = ["cold_outreach", "instagram", "youtube", "x", "facebook",
           "website_form", "referral", "other"]
STATUSES = ["New", "Contacted", "Replied", "Qualified",
            "Call Booked", "Customer", "Lost"]

SOURCE_POINTS = {"referral": 20, "website_form": 18, "instagram": 12,
                 "youtube": 12, "facebook": 10, "x": 10,
                 "cold_outreach": 6, "other": 8}
STATUS_POINTS = {"New": 0, "Contacted": 8, "Replied": 18, "Qualified": 26,
                 "Call Booked": 30, "Customer": 30, "Lost": 0}


def lead_services(lead) -> list:
    try:
        v = json.loads(lead.services or "[]")
        return v if isinstance(v, list) else []
    except (ValueError, TypeError):
        return []


def score_lead(lead, today: dt.date | None = None) -> dict:
    today = today or dt.datetime.now(
        dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    reasons, score = [], 0

    services = [s for s in lead_services(lead) if s in SERVICES]
    if services:
        pts = min(10 + 5 * (len(services) - 1), 25)
        score += pts
        reasons.append(f"+{pts} Service fit: needs {', '.join(services)}")
    else:
        reasons.append("+0 No service need recorded yet")

    pts = SOURCE_POINTS.get(lead.source, 8)
    score += pts
    reasons.append(f"+{pts} Source quality: {lead.source.replace('_', ' ')}")

    pts = STATUS_POINTS.get(lead.status, 0)
    score += pts
    reasons.append(f"+{pts} Engagement stage: {lead.status}")

    contact = 0
    if lead.phone.strip():
        contact += 5
    if lead.email.strip():
        contact += 5
    if lead.contact_person.strip():
        contact += 5
    score += contact
    reasons.append(f"+{contact} Contact completeness: "
                   f"{'phone ' if lead.phone.strip() else ''}"
                   f"{'email ' if lead.email.strip() else ''}"
                   f"{'contact person' if lead.contact_person.strip() else ''}".strip()
                   or "+0 Contact completeness: none recorded")

    if lead.follow_up_date:
        delta = (lead.follow_up_date - today).days
        if lead.status in ("Customer", "Lost"):
            reasons.append("+0 Follow-up recency: closed lead")
        elif delta < 0:
            score += 2
            reasons.append(f"+2 Follow-up overdue by {-delta} day(s) — act now")
        elif delta <= 3:
            score += 10
            reasons.append("+10 Follow-up due within 3 days")
        elif delta <= 14:
            score += 6
            reasons.append("+6 Follow-up planned within 2 weeks")
        else:
            score += 3
            reasons.append("+3 Follow-up planned later")
    else:
        reasons.append("+0 No follow-up date set")

    if lead.last_interaction_date:
        age = (today - lead.last_interaction_date).days
        if age <= 7:
            score += 5
            reasons.append("+5 Interacted within the last week")
        elif age <= 30:
            score += 2
            reasons.append("+2 Interacted within the last month")

    score = max(0, min(100, score))
    band = "Hot" if score >= 70 else "Warm" if score >= 45 else "Cold"
    return {"score": score, "band": band, "reasons": reasons}
