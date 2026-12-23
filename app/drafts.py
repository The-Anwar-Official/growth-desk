"""Template-based outreach drafts. Draft only — a human reviews and sends.
Every draft carries an opt-out line. No auto-sending anywhere."""
from .scoring import lead_services

OPT_OUT_EN = "If this is not relevant, just reply 'stop' and I will not message again."
OPT_OUT_HI = "Agar ye kaam ka nahi hai to bas 'stop' likh dijiye, main dobara message nahi karunga."


def _service_phrase(services, lang):
    if not services:
        return "website aur online growth" if lang == "hindi" else "your website and online growth"
    if len(services) == 1:
        return services[0]
    return ", ".join(services[:-1]) + (" aur " if lang == "hindi" else " and ") + services[-1]


def generate_draft(lead, business, kind="first_contact", language="english", tone="friendly"):
    services = lead_services(lead)
    svc = _service_phrase(services, language)
    person = lead.contact_person.strip() or lead.name
    biz = business.name
    formal = tone == "formal"

    if language == "hindi":
        greet = f"Namaste {person} ji," if formal else f"Namaste {person},"
        if kind == "follow_up":
            body = (f"{greet}\n\nMain {biz} se hoon. Kuch din pehle {lead.name} ke liye "
                    f"{svc} par baat hui thi, usi par follow-up kar raha hoon. "
                    f"Kya is hafte 10 minute ki chhoti si call ho sakti hai? "
                    f"Main pehle aapki zaroorat samjhunga, phir hi koi sujhav dunga.\n\n"
                    f"Dhanyavaad,\n{biz}\n\n{OPT_OUT_HI}")
        else:
            body = (f"{greet}\n\nMain {biz} se hoon. Maine {lead.name} ko dekha aur laga "
                    f"ki {svc} me hum aapki madad kar sakte hain. Hum chhote businesses "
                    f"ke liye simple, tez aur bharosemand kaam karte hain.\n\n"
                    f"Kya main aapko 2-3 chhote sujhav bhej dun jo aapke kaam aa sakte hain? "
                    f"Koi dabav nahi hai.\n\nDhanyavaad,\n{biz}\n\n{OPT_OUT_HI}")
    else:
        greet = f"Dear {person}," if formal else f"Hi {person},"
        if kind == "follow_up":
            body = (f"{greet}\n\nFollowing up from {biz} on our earlier note about "
                    f"{svc} for {lead.name}. Would a short 10-minute call this week work? "
                    f"I will first understand what you need, and only then suggest anything.\n\n"
                    f"Thanks,\n{biz}\n\n{OPT_OUT_EN}")
        else:
            body = (f"{greet}\n\nI am from {biz}. I came across {lead.name} and felt we "
                    f"could help with {svc}. We work with small businesses on simple, "
                    f"fast, trustworthy digital work.\n\n"
                    f"May I send you 2-3 small suggestions that could help? No pressure at all.\n\n"
                    f"Thanks,\n{biz}\n\n{OPT_OUT_EN}")
    return body
