"""Step 4 content planner helpers. Template-based draft helper:
clearly NOT AI — editable starting text from the topic/platform/purpose."""

PLATFORMS = ["Instagram", "YouTube", "X", "Facebook"]
FORMATS = ["Reel/Short", "Story", "Image", "Carousel", "Text post", "Long video"]
AUDIENCES = ["local businesses", "startups", "SEO seekers", "general"]
PURPOSES = ["educate", "build trust", "show work", "attract leads", "promote service"]
CONTENT_STATUSES = ["Idea", "Draft", "In Review", "Approved", "Scheduled",
                    "Published", "Rejected"]

# Valid status transitions. Published is final (archive instead of unpublishing).
TRANSITIONS = {
    "Idea": {"Draft", "Rejected"},
    "Draft": {"In Review", "Idea", "Rejected"},
    "In Review": {"Approved", "Rejected", "Draft"},
    "Approved": {"Scheduled", "Draft", "In Review"},
    "Scheduled": {"Published", "Approved"},
    "Published": set(),
    "Rejected": {"Draft", "Idea"},
}

PLATFORM_TIPS = {
    "Instagram": "Hook in the first line, save-worthy tip, 3-5 hashtags at the end.",
    "YouTube": "Say the benefit in the first 3 seconds, one idea per Short.",
    "X": "One sharp point, short lines, end with a question.",
    "Facebook": "Plain language, local example, invite comments.",
}
PURPOSE_CTA = {
    "educate": "Save this for later and share it with a business owner who needs it.",
    "build trust": "Follow for one practical digital tip every week.",
    "show work": "Want something like this for your business? Message us.",
    "attract leads": "Comment or message us and we will reply with next steps.",
    "promote service": "Message us to book a free discussion about your business.",
}


def draft_caption(topic, platform, fmt, purpose, audience):
    topic = (topic or "your topic").strip()
    cta = PURPOSE_CTA.get(purpose, PURPOSE_CTA["educate"])
    if fmt in ("Reel/Short", "Long video"):
        body = (f"Hook (first 3 seconds): \"Most {audience} get {topic} wrong.\"\n"
                f"Point 1: What {topic} actually means, in plain words.\n"
                f"Point 2: One small example from a real business problem.\n"
                f"Point 3: One thing to do today.\n"
                f"Close: {cta}")
    elif fmt == "Carousel":
        body = (f"Slide 1: {topic} — what every {audience[:-1] if audience.endswith('s') else audience} should know\n"
                f"Slide 2: The common mistake\nSlide 3: What to do instead\n"
                f"Slide 4: Quick checklist\nSlide 5: {cta}")
    elif fmt == "Story":
        body = (f"Question sticker: \"Do you struggle with {topic}?\"\n"
                f"Frame 2: One-line answer in plain words.\nFrame 3: {cta}")
    else:
        body = (f"{topic}: a plain-language note for {audience}.\n\n"
                f"Many businesses hear about {topic} but nobody explains what it "
                f"means for daily work. Start small: pick one page, one profile, "
                f"or one post, fix that first, then measure.\n\n{cta}")
    return {
        "caption": body,
        "cta": cta,
        "platform_tip": PLATFORM_TIPS.get(platform, ""),
        "angles": [
            f"Common mistake: what {audience} usually get wrong about {topic}",
            f"Before/after: a small fix related to {topic} and its result",
            f"Checklist: 3 quick checks for {topic} anyone can do today",
            f"Myth vs fact about {topic}, explained simply",
        ],
        "note": "Template draft, not AI — edit it in your own words before review.",
    }
