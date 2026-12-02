package eaief.policy

import rego.v1

right(term) := term.value if { "value" in object.keys(term) }

right(term) := input.attributes[term.value_attribute] if { "value_attribute" in object.keys(term) }

matches(term) if {
    term.op == "equals"
    input.attributes[term.attribute] == right(term)
}

matches(term) if {
    term.op == "contains"
    right(term) in input.attributes[term.attribute]
}

matched contains rule.id if {
    some rule in input.rules
    every term in rule.when { matches(term) }
}

decision := {"epoch": input.epoch, "rules": sort(matched)}
