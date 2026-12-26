from tests.helpers import product, register

EXPERIMENT = {
    "experiment_key": "new-button", "name": "New button", "hypothesis": "It helps", "start_at": "2026-01-01T00:00:00Z", "end_at": "2026-02-01T00:00:00Z",
    "control_group": "control", "treatment_groups": ["blue", "green"], "primary_metric": "purchase", "status": "completed",
    "assignment": {"randomized": True, "allocation": "equal"},
}


def create(client, headers, product_id, **changes):
    reply = client.post(f"/api/v1/experiments?product_id={product_id}", headers=headers, json={**EXPERIMENT, **changes})
    assert reply.status_code == 201, reply.text
    return reply.json()["id"]


def arms(**counts):
    return {"arms": [{"arm": name, "participants": n, "conversions": c} for name, (n, c) in counts.items()]}


def test_outcomes_are_validated_stored_and_reported(client):
    headers = register(client)
    product_id = product(client, headers)
    experiment = create(client, headers, product_id)
    url = f"/api/v1/experiments/{experiment}"
    assert client.get(f"{url}/report", headers=headers).status_code == 409
    assert client.put(f"{url}/outcomes", headers=headers, json=arms(control=(10, 11))).status_code == 422
    assert client.put(f"{url}/outcomes", headers=headers, json=arms(red=(10, 1))).status_code == 422

    saved = client.put(f"{url}/outcomes", headers=headers, json=arms(control=(2000, 400), blue=(2000, 500), green=(2000, 404)))
    assert saved.status_code == 200 and len(saved.json()) == 3
    report = client.get(f"{url}/report", headers=headers).json()
    assert report["verdict"] == "improved" and report["randomized"] and report["correction"] == "Holm"
    by_arm = {item["arm"]: item for item in report["comparisons"]}
    assert by_arm["blue"]["statistically_significant"] and not by_arm["green"]["statistically_significant"]
    assert by_arm["green"]["adjusted_p_value"] >= by_arm["green"]["p_value"]

    # Recording again replaces the counts instead of adding rows.
    client.put(f"{url}/outcomes", headers=headers, json=arms(control=(2000, 400), blue=(2000, 401), green=(2000, 404)))
    assert client.get(f"{url}/report", headers=headers).json()["verdict"] == "inconclusive"

    other = register(client, "other@example.com", "Other")
    assert client.get(f"{url}/report", headers=other).status_code == 404
    assert client.put(f"{url}/outcomes", headers=other, json=arms(control=(1, 1))).status_code == 404


def test_uneven_arms_block_a_verdict(client):
    headers = register(client)
    experiment = create(client, headers, product(client, headers), treatment_groups=["blue"])
    url = f"/api/v1/experiments/{experiment}"
    client.put(f"{url}/outcomes", headers=headers, json=arms(control=(5000, 1000), blue=(3000, 900)))
    report = client.get(f"{url}/report", headers=headers).json()
    assert report["sample_ratio_mismatch"]["detected"] and report["verdict"] == "inconclusive"


def test_outcomes_from_events_need_exposure_before_conversion(client):
    headers = register(client)
    product_id = product(client, headers)
    experiment = create(client, headers, product_id, treatment_groups=["blue"])
    events = []

    def add(user, name, minute, **properties):
        events.append({"product_id": product_id, "event_name": name, "user_id": user, "session_id": user, "properties": properties,
                       "event_timestamp": f"2026-01-05T10:{minute:02d}:00Z"})

    exposure = {"experiment_key": "new-button"}
    add("a", "experiment_exposed", 1, variant="control", **exposure)
    add("a", "payment_completed", 2)
    add("b", "experiment_exposed", 1, variant="control", **exposure)
    add("c", "payment_completed", 0)  # bought before seeing it
    add("c", "experiment_exposed", 1, variant="blue", **exposure)
    add("d", "experiment_exposed", 1, variant="blue", **exposure)
    add("d", "payment_completed", 3)
    add("e", "experiment_exposed", 1, variant="blue", **exposure)
    add("e", "experiment_exposed", 2, variant="control", **exposure)  # saw both, excluded
    assert client.post("/api/v1/events/batch", headers=headers, json={"events": events}).status_code == 200
    url = f"/api/v1/experiments/{experiment}/outcomes/from-events"
    reply = client.post(url, headers=headers, json={"conversion_event": "payment_completed"})
    assert reply.status_code == 200, reply.text
    assert {item["arm"]: (item["participants"], item["conversions"]) for item in reply.json()} == {"control": (2, 1), "blue": (2, 1)}
    missing = client.post(url, headers=headers, json={"conversion_event": "payment_completed", "exposure_event": "nothing"})
    assert missing.status_code == 422 and "experiment_key" in missing.json()["detail"]
