package eaief.policy

import rego.v1

matches(term) if {
    term.op == "equals"
    input.attributes[term.attribute] == term.value
}

matches(term) if {
    term.op == "contains"
    term.value in input.attributes[term.attribute]
}

matched contains rule.id if {
    some rule in input.rules
    every term in rule.when { matches(term) }
}

decision := {"epoch": input.epoch, "rules": sort(matched)}
