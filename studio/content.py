"""Deterministic editorial fixtures. Unsupported factual subjects require research."""

import re
from .db import digest

NASA = "https://science.nasa.gov/moon/facts/"
ESA = "https://www.esa.int/ESA_Multimedia/Images/2021/09/Moon_facts_The_far_side_of_the_Moon"
MOON_IDEA = "Why does the Moon always show us the same face?"
LUNAR = [
    (
        "A familiar face",
        "Pick a dark marking on the Moon tonight. Look for it again next month. The bright edge will have moved, yet the same familiar markings will still face you.",
    ),
    (
        "A moving viewpoint",
        "Picture a chair in the middle of an empty room. Walk a circle around it, keeping your nose pointed at the seat. Halfway around, pause and look over your shoulder.",
    ),
    (
        "One turn",
        "You are facing the opposite wall. Finish the circle and you have turned your body completely around. Keeping one face toward the chair required a full rotation.",
    ),
    (
        "The lunar clock",
        "Earth and the Moon follow that same geometry. The Moon takes about twenty seven days to turn once on its axis. In that time it also completes one trip around Earth.",
    ),
    (
        "Across the horizon",
        "Now imagine standing on the far side. Sunlight reaches that landscape too. Far side describes its position relative to Earth. A name that sounds like permanent midnight actually describes a viewing angle.",
    ),
    (
        "Look again",
        "Next time you find that familiar marking, let it stand in for the nose in our experiment. Its steady gaze is a sign of motion. A whole rotating world is keeping time.",
    ),
]


def lunar_subject(idea):
    return bool(
        re.search(r"\b(moon|lunar)\b", idea, re.I) and re.search(r"face|side|rotat|tidal lock", idea, re.I)
    )


def research(project):
    if project["content_type"] in ("fiction", "speculative"):
        return {
            "kind": project["content_type"],
            "claims": [],
            "sources": [],
            "method": "invented scenario",
            "requires_editor": True,
        }
    if not lunar_subject(project["idea"]):
        raise ValueError(
            "Offline research has no verified evidence pack for this topic. Use a fictional concept or the lunar rotation example."
        )
    return {
        "kind": "educational",
        "method": "curated offline evidence",
        "sources": [
            {
                "id": "nasa",
                "url": NASA,
                "publisher": "NASA",
                "publication_date": None,
                "reviewed": "2026-12-03",
            },
            {
                "id": "esa",
                "url": ESA,
                "publisher": "ESA",
                "publication_date": "2021-09-29",
                "reviewed": "2026-12-03",
            },
        ],
        "claims": [
            {"claim": "The Moon rotates once for every orbit around Earth.", "sources": ["nasa", "esa"]},
            {"claim": "The far side receives sunlight.", "sources": ["nasa", "esa"]},
        ],
        "requires_editor": True,
    }


def script(project):
    if project["content_type"] in ("educational", "factual"):
        return LUNAR
    idea = " ".join(project["idea"].split()[:22]).rstrip(".?!")
    return [
        (
            "The last entry",
            f"Imagine opening a notebook and finding this line in your own handwriting. {idea}. Beneath it someone has drawn a map of the building where you work.",
        ),
        (
            "After hours",
            "At the bottom of the map, a narrow staircase leads to a room you have never seen. You wait until the night shift leaves. The stairs are exactly where the pencil marks promised.",
        ),
        (
            "The recording",
            "A tiny recorder sits on the floor. When you press play, your own voice begins describing the room. You hear a chair move behind the microphone. Then you hear yourself laughing.",
        ),
        (
            "A second look",
            "Back upstairs, you spread the notebook under the desk lamp. The marks you took for doorways are dates. The darkest pencil line ends on the page for tomorrow.",
        ),
        (
            "A different ending",
            "You spend the last hour before dawn changing one thing. Where the line stops, you draw an open door. Downstairs, a hinge moves. The recorder clicks on again.",
        ),
        (
            "First light",
            "This time you leave a message for whoever finds the book next. You tell them where the pencil is. By the time you reach the street, there is light in the windows.",
        ),
    ]


def storyboard(project):
    return [
        {
            "id": f"scene-{i + 1}",
            "title": title,
            "narration": narration,
            "variant": ("orbit", "surface", "alignment", "orbit", "surface", "alignment")[i],
            "seed": int(digest([project["idea"], i])[:7], 16),
        }
        for i, (title, narration) in enumerate(script(project))
    ]
