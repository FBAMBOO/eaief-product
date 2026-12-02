# Event sinks and signed webhooks

Run the WP-03 outbox dispatcher with `dispatch_one(store, context, sink, holder, ttl_seconds)`. It acknowledges a leased event only after `publish` succeeds. A failed or interrupted publication leaves that event eligible for replay after the lease. Receivers must process the event ID idempotently.

* `InProcessSink(handlers, timeout=5)` invokes each async handler with the context and event. It attempts the remaining handlers after a failure, then raises to retain the outbox entry. Already successful handlers may receive the same event again.
* `LogSink(logger)` emits the structured fields `event_id`, `event_type` and `event_subject`. Payloads, identity attributes, connection details and signing material stay outside the log.
* `WebhookSink.destination(url, hosts, clock, references, providers, limits)` posts the exact canonical CloudEvents JSON. Supply one or two distinct `SecretReference` values and matching `SecretProvider` instances. Provision a random HMAC key as base64, optionally prefixed with `whsec_`, only in the secret provider.

A destination must use HTTPS and match the hostname allow-list. An explicit `allow_http=True` permits cleartext on allowed public destinations. Before connecting, the sender validates every resolved address, blocks private, reserved, link-local and multicast destinations, and connects to a vetted numeric address. TLS verifies the original hostname. Redirects are rejected. `Limits(connect, total, response_bytes)` bounds connection, full exchange and response body. The defaults are 2 seconds, 5 seconds and 65,536 bytes. Every non-2xx status, timeout or transport failure is a publication failure. The shared outbound client implements the injectable `Post` transport. Its source GET operation has a separate redirect policy. [HTTP configuration](source-inputs.md#outbound-http)

## Verifying a delivery

Use the exact received body bytes. The signed input is the UTF-8 event ID, a dot, the decimal Unix timestamp, a dot and the body. The sender sets `webhook-id`, `webhook-timestamp` and `webhook-signature`. Each HMAC-SHA256 signature uses the format `v1,<base64>`. During rotation both signatures appear separated by a space.

```python
from standardwebhooks.webhooks import Webhook

verified_event = Webhook(receiver_secret).verify(raw_request_body, request_headers)
```

The Standard Webhooks receiver checks the signature in constant time and enforces a five-minute timestamp tolerance. Reject verification errors before processing any event. Record accepted event IDs idempotently to prevent duplicate effects within the timestamp window. Start rotation by provisioning the new key at the receiver and sender, publish with both keys during the overlap, then retire the former key. The development suite exercises verification with each key, tampered bytes, a forged signature and a stale signed timestamp. [Standard Webhooks specification](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md)

For a custom sink, run `event_sink_kit.check_behaviour(sink, ctx, event, observe)` with a fresh observer that returns the sequence of received event IDs.
