"""The physical inspection: things no software can see, so we ask you.

Mining leaves no flag in firmware. What it leaves is heat damage and
evidence of someone having been inside the card.
"""

from __future__ import annotations

from typing import Callable, List

from .model import LOG, PAST, SUS, Finding

# (key, question, title if yes, what it means)
QUESTIONS = [
    ("oil", "Is there dark, oily or glossy residue on the PCB edges near the memory chips or VRMs?",
     "Thermal pads have been sweating oil",
     "Silicone oil bleeds out of thermal pads that sat near 100°C for months. Common on mining cards."),
    ("discoloration", "Is the back of the PCB yellowed or browned around the GPU core or memory?",
     "The PCB is heat-tinted",
     "Solder mask discolours after long periods at high temperature."),
    ("vbios", "Does the VBIOS version fail to match any stock BIOS listed for this exact model?",
     "The VBIOS is not a stock one",
     "A reflashed VBIOS usually means changed memory timings or power limits, which is what miners do."),
    ("screws", "Are warranty stickers missing or broken, or are the cooler screws chewed up?",
     "Someone has been inside it",
     "The cooler has been off. Could be a careful repaste, could be a refurbisher hiding wear."),
    ("fans", "Do the fans rattle, wobble or grind, or look newer than the rest of the card?",
     "The fans are worn out or have been swapped",
     "Fan bearings are the first thing to go after years at constant high speed."),
    ("dust", "Is there baked-on dust deep in the fins, or is a used card suspiciously spotless inside?",
     "The heatsink tells a story",
     "Caked dust means long unattended runtime; a deep-cleaned used card may have been prepared for sale."),
]


def interview(ask: Callable[[str], str] = input) -> List[Finding]:
    """Ask each question; every 'yes' becomes a circumstantial finding."""
    print("Physical inspection. Answer y/n (Enter skips a question).\n")
    found = []
    for key, question, title, meaning in QUESTIONS:
        try:
            answer = ask(f"  {question} [y/N] ").strip().lower()
        except EOFError:
            break
        if answer.startswith("y"):
            found.append(Finding(PAST, f"inspect:{key}", title, count=1, severity=SUS, scope=LOG,
                                 meaning=meaning + " (Your own observation; circumstantial.)"))
    print()
    return found
