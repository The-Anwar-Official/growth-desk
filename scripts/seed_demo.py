"""DEMO seed — fictional Jaipur businesses, clearly labelled demo data.
Not auto-loaded. Run: python scripts/seed_demo.py
Demo login: demo@growthdesk.local / demo12345"""
import datetime as dt, json, sys
sys.path.insert(0, ".")
from app.db import SessionLocal, init_db
from app.models import (Activity, Business, ContentItem,
                        KnowledgeEntry, Lead, User)
from app.security import hash_password
from sqlalchemy import select

init_db(); db = SessionLocal(); today = dt.date.today()
if db.scalar(select(User).where(User.email == "demo@growthdesk.local")):
    print("Demo already seeded"); raise SystemExit
biz = Business(name="Demo Digital (DEMO)", phone="9000000000", address="Jaipur (demo)")
db.add(biz); db.flush()
db.add(User(business_id=biz.id, name="Demo User", email="demo@growthdesk.local",
            password_hash=hash_password("demo12345")))
demo = [
    ("Sharma Sweets (demo)", "Ramesh", "9876500001", "referral", ["Web Development", "SEO"], "Replied", 1),
    ("Jaipur Jewels (demo)", "Priya", "9876500002", "instagram", ["Social Media", "UI/UX"], "New", 3),
    ("City Clinic (demo)", "Dr. Khan", "9876500003", "website_form", ["Google Business Profile"], "Qualified", -2),
    ("Pink City Tours (demo)", "Vikram", "9876500004", "cold_outreach", ["SEO", "GEO/AEO"], "Contacted", 5),
]
for name, person, phone, source, services, status, due in demo:
    lead = Lead(business_id=biz.id, name=name, contact_person=person, phone=phone,
                source=source, services=json.dumps(services), status=status,
                notes="Demo lead — fictional business for trying the app.",
                next_step="Follow up", follow_up_date=today + dt.timedelta(days=due),
                last_interaction_date=today - dt.timedelta(days=2))
    db.add(lead); db.flush()
    db.add(Activity(business_id=biz.id, lead_id=lead.id, note="Demo activity: first call done."))
db.add_all([
    ContentItem(business_id=biz.id, platform="Instagram", topic="Google Business Profile basics (demo)",
                format="Reel/Short", purpose="educate", audience="local businesses",
                caption="Demo caption — edit before use.", status="In Review",
                scheduled_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)),
    ContentItem(business_id=biz.id, platform="YouTube", topic="Website speed mistakes (demo)",
                format="Reel/Short", purpose="build trust", audience="startups",
                caption="Demo script — edit before use.", status="Idea"),
    KnowledgeEntry(business_id=biz.id, topic="Website price (demo)",
                   question="Website ka price kya hai?",
                   answer="Demo answer: price depends on pages and features. "
                          "Share your requirement and we will quote clearly.",
                   keywords="website, price, cost, charges"),
    KnowledgeEntry(business_id=biz.id, topic="Services (demo)",
                   question="Aap kya services dete ho?",
                   answer="Demo answer: web development, UI/UX, SEO, GEO/AEO, "
                          "Google Business Profile and social media.",
                   keywords="services, service, kaam, work"),
])
db.commit(); print("Demo seeded. Login: demo@growthdesk.local / demo12345")
