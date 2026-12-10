"""Which labels and relationships a statement names (`shuttle.graph.touched`): the parser
behind the lit-up schema on the live page. Text only; nothing is run."""

from shuttle.graph.touched import Touch, touched, written

LABELS = ["Customer", "Subscription", "Invoice", "Ticket", "Employee", "Service", "Doc"]
ENDS = {
    "HAS_SUBSCRIPTION": [("Customer", "Subscription")],
    "HAS_INVOICE": [("Subscription", "Invoice")],
    "OPENED": [("Customer", "Ticket")],
    "HANDLED_BY": [("Ticket", "Employee")],
    "DEPENDS_ON": [("Service", "Service")],
    "WRITTEN_BY": [("Doc", "Employee"), ("Ticket", "Employee")],
}


def names(text, params=None):
    return [
        t.name if t.kind == "label" else f"{t.start}-{t.name}->{t.end}"
        for t in touched(text, LABELS, ENDS, params)
    ]


def test_a_path_is_read_in_the_order_it_is_written():
    query = (
        "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->"
        "(i:Invoice {status: 'overdue'}) RETURN c.name AS customer, count(i) AS n"
    )
    assert names(query) == [
        "Customer",
        "Customer-HAS_SUBSCRIPTION->Subscription",
        "Subscription",
        "Subscription-HAS_INVOICE->Invoice",
        "Invoice",
    ]
    assert touched(query, LABELS, ENDS)[1] == Touch(
        "relationship", "HAS_SUBSCRIPTION", "Customer", "Subscription"
    )


def test_a_path_written_backwards_lights_the_same_relationships():
    query = (
        "MATCH (i:Invoice)<-[:HAS_INVOICE]-(s:Subscription)<-[:HAS_SUBSCRIPTION]-(c:Customer) "
        "RETURN c"
    )
    assert names(query) == [
        "Invoice",
        "Subscription-HAS_INVOICE->Invoice",
        "Subscription",
        "Customer-HAS_SUBSCRIPTION->Subscription",
        "Customer",
    ]


def test_an_unlabelled_node_takes_the_label_the_relationship_or_its_variable_gives_it():
    # the middle node has no label: HAS_SUBSCRIPTION can only arrive at a Subscription
    query = "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->()-[:HAS_INVOICE]->(i) RETURN sum(i.amount)"
    assert names(query) == [
        "Customer",
        "Customer-HAS_SUBSCRIPTION->Subscription",
        "Subscription",
        "Subscription-HAS_INVOICE->Invoice",
        "Invoice",
    ]
    # a variable used again without its label keeps it
    query = "MATCH (c:Customer) WITH c MATCH (c)-[:OPENED]->(t) RETURN count(t)"
    assert names(query) == ["Customer", "Customer-OPENED->Ticket", "Ticket"]
    assert names("MATCH (n) WHERE n:Customer RETURN count(n)") == ["Customer"]


def test_a_type_with_several_endpoints_is_matched_to_the_labels_beside_it():
    assert names("MATCH (d:Doc)-[:WRITTEN_BY]->(e:Employee) RETURN e") == [
        "Doc",
        "Doc-WRITTEN_BY->Employee",
        "Employee",
    ]
    # one end unknown: both pairs fit, and no label is guessed for it
    assert names("MATCH (x)-[:WRITTEN_BY]->(e:Employee) RETURN x") == [
        "Doc-WRITTEN_BY->Employee",
        "Ticket-WRITTEN_BY->Employee",
        "Employee",
    ]
    # the wrong way round for the schema: no relationship is lit
    assert names("MATCH (e:Employee)-[:WRITTEN_BY]->(d:Doc) RETURN d") == ["Employee", "Doc"]
    # no direction written: either way fits
    assert "Doc-WRITTEN_BY->Employee" in names("MATCH (e:Employee)-[:WRITTEN_BY]-(d:Doc) RETURN d")


def test_variable_length_untyped_and_self_relationships():
    assert names("MATCH (s:Service)-[:DEPENDS_ON*1..3]->(d:Service) RETURN d") == [
        "Service",
        "Service-DEPENDS_ON->Service",
    ]
    assert names("MATCH (t:Ticket)--(e:Employee) RETURN e") == [
        "Ticket",
        "Ticket-HANDLED_BY->Employee",
        "Ticket-WRITTEN_BY->Employee",
        "Employee",
    ]
    assert names("MATCH (c:Customer)-[r]->(t:Ticket) RETURN type(r)") == [
        "Customer",
        "Customer-OPENED->Ticket",
        "Ticket",
    ]


def test_text_in_strings_comments_and_calls_is_not_a_pattern():
    query = """
    // (x:Ticket) in a comment
    MATCH (c:Customer {name: '(t:Ticket)-[:OPENED]->'}) /* (e:Employee) */
    WHERE c.note = "(s:Service)" RETURN count(c), collect(c.name)
    """
    assert names(query) == ["Customer"]
    assert names("MATCH (n:Unknown)-[:NOT_THERE]->(m:Customer) RETURN m") == ["Customer"]
    assert names("RETURN 1") == []


def test_a_label_given_as_a_parameter_is_resolved():
    lookup = "MATCH (x:$($owner)) WHERE x[$property] IS NOT NULL RETURN DISTINCT x[$property]"
    assert names(lookup, {"owner": "Invoice", "property": "status"}) == ["Invoice"]
    assert names(lookup) == [] and names(lookup, {"owner": "No Such"}) == []
    by_type = "MATCH ()-[x:$($owner)]->() RETURN count(x)"
    assert names(by_type, {"owner": "HAS_INVOICE"}) == [
        "Subscription-HAS_INVOICE->Invoice",
        "Subscription",
        "Invoice",
    ]


def test_a_write_names_the_labels_it_changes():
    pay = """
    MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: $s})
    WITH c, sum(i.amount) AS owed ORDER BY owed DESC LIMIT 1
    MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: $s})
    SET i.status = $to, i.paid_on = date($on)
    RETURN c.name AS customer, count(i) AS invoices, owed
    """
    assert written(pay, LABELS) == ("Invoice",)
    assert names(pay)[:3] == ["Customer", "Customer-HAS_SUBSCRIPTION->Subscription", "Subscription"]
    made = (
        "MATCH (c:Customer {name: 'x'}) CREATE (c)-[:OPENED]->(t:Ticket {id: 1}) "
        "SET c.n = 1, t.x = 2"
    )
    assert written(made, LABELS) == ("Customer", "Ticket")
    assert written("MATCH (t:Ticket) DETACH DELETE t", LABELS) == ("Ticket",)
    assert written("MATCH (c:Customer) RETURN c", LABELS) == ()
