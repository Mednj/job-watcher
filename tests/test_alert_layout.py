from app.telegram import format_message, freshness

NOW = 1_800_000_000


def alert(**extra):
    return {
        "source": "linkedin", "title": "Alternant DevOps", "company": "Orange",
        "location": "Paris", "contract": "Alternance", "url": "https://www.linkedin.com/jobs/view/1",
        "published_label": "", "published_at": None, "last_seen": NOW, **extra,
    }


def test_freshness_leads_with_precise_age_or_the_site_label():
    assert freshness(alert(published_label="il y a 3 minutes"), NOW) == "⚡ Published 3 min ago"
    assert freshness(alert(published_label="à l'instant"), NOW) == "⚡ Published just now"
    assert freshness(alert(published_label="il y a 2 heures"), NOW) == "🕒 Published 2 h ago"
    assert freshness(alert(published_label="aujourd'hui"), NOW) == "🕒 Published aujourd'hui"
    assert freshness(alert(published_at="2026-12-11"), NOW) == "🕒 Publication time not given"
    assert freshness(alert(), NOW) == "🕒 Publication time not given"
    # Time keeps moving between discovery and delivery.
    assert freshness(alert(published_label="il y a 3 minutes"), NOW + 600) == (
        "⚡ Published 13 min ago"
    )


def test_alert_is_short_and_shows_search_and_tier():
    message = format_message(alert(published_label="il y a 1 minute",
                                   matched_searches=["Cloud <Paris>"], match_tier="possible"))
    lines = message.splitlines()
    assert lines[0].startswith("<b>⚡ Published") and lines[0].endswith("· LinkedIn")
    assert lines[1] == "<b>Alternant DevOps</b>"
    assert lines[2] == "Orange · Paris · Alternance"
    assert lines[3] == "🔎 Cloud &lt;Paris&gt; · Possible match"
    assert lines[4].startswith('<a href="https://www.linkedin.com/jobs/view/1">')
    assert len(lines) == 5
    plain = format_message(alert(contract="Not listed", source="amazon"))
    assert plain.splitlines()[2] == "Orange · Paris"
    assert plain.splitlines()[3] == "🔎 Strong match"
    assert plain.splitlines()[0].endswith("· Amazon")
