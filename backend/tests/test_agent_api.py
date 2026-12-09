"""The claim agent's own API document, which the AgentCore Gateway makes its tools
from."""

from backend.tests.sign_in import DANA, signed_in

AGENT_API = "/api/agent/openapi.json"
EIGHT = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "search_documents",
    "read_section",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}


def operations(schema):
    return {
        operation["operationId"]: operation
        for operations in schema["paths"].values()
        for operation in operations.values()
    }


def test_the_document_has_exactly_the_claim_agents_eight_operations(client):
    document = client.get(AGENT_API).json()
    assert set(operations(document)) == EIGHT
    whole = operations(client.get("/openapi.json").json())
    for name, operation in operations(document).items():
        assert operation["description"] == whole[name]["description"]
        assert "\n" not in operation["description"]


def test_the_document_leaves_the_address_and_the_key_to_the_deployment(client):
    document = client.get(AGENT_API).json()
    assert "servers" not in document
    parameters = [
        parameter["name"].lower()
        for operation in operations(document).values()
        for parameter in operation.get("parameters", [])
    ]
    assert "x-api-key" not in parameters


def test_the_payment_takes_an_amount(client):
    document = client.get(AGENT_API).json()
    body = operations(document)["pay_claim"]["requestBody"]
    model = body["content"]["application/json"]["schema"]["$ref"].split("/")[-1]
    payment = document["components"]["schemas"][model]
    assert payment["required"] == ["amount"]


def test_the_document_needs_the_key_or_a_sign_in(anyone):
    assert anyone.get(AGENT_API).status_code == 401
    assert anyone.get(AGENT_API, headers=signed_in(DANA)).status_code == 200
