import pytest

from app.dedupe import fingerprint
from app.models import Job, SearchInput
from app.store import Store


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        (("Alternant DevOps (H/F)", "Orange", "Paris (75)"),
         ("Alternant DevOps F/H", "ORANGE", "Paris, Île-de-France"), True),
        (("Ingénieur Cloud", "Société Générale", "75008 Paris"),
         ("Ingenieur cloud", "Societe Generale", "Paris 8e"), True),
        (("Alternant DevOps", "Orange", "Paris"), ("Alternant DevOps", "Orange", "Lyon"), False),
        (("Alternant DevOps", "Orange", "Paris"), ("Alternant Data", "Orange", "Paris"), False),
        (("Alternant DevOps", "Orange", "Saint-Denis"),
         ("Alternant DevOps", "Orange", "Saint-Étienne"), False),
    ],
)
def test_fingerprint(a, b, same):
    assert (fingerprint(*a) == fingerprint(*b)) is same


def test_unknown_company_never_groups():
    assert fingerprint("Dev", "Not listed", "Paris") is None
    assert fingerprint("", "Orange", "Paris") is None


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "dedupe.sqlite3"))
    yield database
    database.close()


def scan(store, source, jobs):
    saved = next((s for s in store.searches() if s["name"] == source), None) or store.add_search(
        SearchInput(name=source, source=source, keywords="devops")
    )
    config = SearchInput.model_validate(saved).for_source(source)
    return store.record_scan(saved["id"], config, jobs, 1)


def offer(source, number, title="Alternant DevOps (H/F)", city="Paris"):
    return Job(source, number, title, "Orange", city, f"https://x.test/{source}/{number}")


def test_same_offer_on_another_board_is_not_alerted_twice(store):
    assert scan(store, "linkedin", [offer("linkedin", "1")]) == 1
    assert scan(store, "hellowork", [offer("hellowork", "9", "Alternant DevOps F/H")]) == 0
    status = {j["key"]: j["status"] for j in store.jobs()}
    assert status == {"linkedin:1": "pending", "hellowork:9": "duplicate"}
    prints = {j["fingerprint"] for j in store.jobs()}
    assert prints == {"alternant devops|orange|paris"}
    assert store.summary()["found_24h"] == 1


def test_never_merges_what_could_be_two_real_openings(store):
    scan(store, "linkedin", [offer("linkedin", "1")])
    # Same title on the same board: a second opening, still alerted.
    assert scan(store, "linkedin", [offer("linkedin", "1"), offer("linkedin", "2")]) == 1
    # Another city on another board: a different offer, alerted.
    assert scan(store, "hellowork", [offer("hellowork", "9", city="Lyon")]) == 1


def test_only_alerted_recent_offers_suppress(store):
    scan(store, "linkedin", [offer("linkedin", "1")])
    store.db.execute("UPDATE user_job_state SET status='baseline'")
    store.db.commit()
    assert scan(store, "hellowork", [offer("hellowork", "9")]) == 1
    store.db.execute("UPDATE user_job_state SET status='sent',detected_at=detected_at-40*86400")
    store.db.commit()
    assert scan(store, "wttj", [offer("wttj", "3")]) == 1


def test_existing_jobs_are_backfilled(tmp_path):
    path = str(tmp_path / "old.sqlite3")
    store = Store(path)
    scan(store, "linkedin", [offer("linkedin", "1")])
    store.db.execute("DROP INDEX jobs_fingerprint")
    store.db.execute("ALTER TABLE jobs DROP COLUMN fingerprint")
    store.db.commit()
    store.close()
    store = Store(path)
    assert store.jobs()[0]["fingerprint"] == "alternant devops|orange|paris"
    store.close()
