"""Step 5 website assistant: answers ONLY from approved knowledge-base
entries via keyword matching. No AI model, no invented answers.
When nothing matches confidently it hands off to a human."""
import re

STOP = {"the", "a", "an", "is", "are", "do", "does", "you", "your", "we",
        "i", "me", "my", "to", "for", "of", "and", "or", "in", "on",
        "what", "how", "can", "please", "tell", "about", "hai", "kya",
        "mujhe", "aap", "ka", "ki", "ke", "mein", "chahiye"}


def tokens(text):
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower())
            if len(t) > 2 and t not in STOP}


def match_entry(entries, message):
    """Return (entry, score) for the best KB match, or (None, 0)."""
    msg = tokens(message)
    if not msg:
        return None, 0
    best, best_score = None, 0
    for e in entries:
        kw = tokens(e.keywords.replace(",", " "))
        topic = tokens(e.topic + " " + (e.question or ""))
        score = 3 * len(msg & kw) + len(msg & topic)
        if score > best_score:
            best, best_score = e, score
    # Need at least one strong keyword hit (3) or two topic-word hits.
    if best and best_score >= 2:
        return best, best_score
    return None, 0


HANDOFF = ("Thanks for asking. I don't have an approved answer for that yet, "
           "so our team will reply to you personally. Please share your name "
           "and phone number if you have not already.")
