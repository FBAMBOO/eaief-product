"""Install the registered additive projection in an isolated copy of the ordinary choice renderer."""
from functools import wraps


def project(original, index_records, question, records, options, tokenize, available):
    prompt, info = original(question, records, options, tokenize, available)
    before, separator, after = prompt.rpartition("\nOptions:\n")
    if not separator:
        return prompt, info
    index = index_records(question, records)
    if not index:
        return prompt, info
    indexed = before + "\n" + index + separator + after
    count = len(tokenize(indexed))
    if count > available:
        return prompt, info
    return indexed, dict(info, line_index_tokens=count)


def install(choices, index_records):
    original = choices.fit_choice_prompt

    @wraps(original)
    def indexed(question, records, options, tokenize, available):
        return project(original, index_records, question, records, options, tokenize, available)

    choices.fit_choice_prompt = indexed
