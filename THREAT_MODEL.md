# Threat Model

`python-multipart` parses untrusted `multipart/form-data`, `application/x-www-form-urlencoded`, and
`application/octet-stream` request bodies. This page defines what counts as a vulnerability in the library.

## Scope

**Covered:** code in the `python_multipart` package.

**Not covered:** frameworks built on it, WAFs and proxies, ASGI or WSGI servers, and your application code.

## Trust boundaries

- **Untrusted:** the request body, and the `Content-Type` value passed to the parser.
- **Trusted:** the parser configuration, your callbacks, and the contents of `UPLOAD_DIR`.

## Security goals

- Malformed input raises `FormParserError` or one of its subclasses.
- `MAX_HEADER_COUNT`, `MAX_HEADER_SIZE`, and `MAX_BODY_SIZE` are enforced.
- `FormParser` enforces `MAX_FIELDS` and `MAX_FIELD_SIZE` on non-file fields for URL-encoded and multipart forms.
- CPU use stays proportional to the size of the input.
- Uploaded files stay inside `UPLOAD_DIR`.
- Temporary files are deleted when `UPLOAD_DELETE_TMP` is `True`.

## What counts as a vulnerability

- Memory or CPU use out of proportion to the input, or a bypass of a configured limit.
- A file written outside `UPLOAD_DIR`.
- A file or field value exposed to a different request.

## What does not count

Report these as public issues if you think they are bugs.

| Report | Why it is not a vulnerability |
|---|---|
| Another parser reads the same request differently (parser differentials) | A difference in parsed output alone does not establish security impact: the attacker controls the whole body and affects only their own request. Specification departures are fixed as normal bugs unless they cause one of the impacts listed above |
| An exception other than `FormParserError` on malformed input | It fails that one request, and it is fixed as a normal bug |
| Memory use from a large body or many fields when limits are not set | `MAX_BODY_SIZE`, `MAX_FIELDS`, and `MAX_FIELD_SIZE` default to unlimited, so you set the limits here or in your server |
| Malicious content in fields, filenames, or file bodies | The library returns what the client sent, and validating it is your job |
| A part's `Content-Transfer-Encoding` decoded wrongly or not at all | [RFC 7578 §4.7](https://www.rfc-editor.org/rfc/rfc7578#section-4.7) deprecates it for `multipart/form-data`, and browsers do not send it. A value that is not decoded holds the bytes the client sent |

## Your responsibilities

- Set body size limits in `MAX_BODY_SIZE` or in your server.
- Treat `name` and `filename` as untrusted, including when you use them in paths or response headers.
- If a WAF or proxy inspects multipart bodies, make it reject requests that do not follow the specification, or forward
  only what it re-serializes. Do not rely on it as your only validation.
- With `UPLOAD_KEEP_FILENAME=True`, an upload replaces any existing file with the same name. Give each user or
  request its own `UPLOAD_DIR`, or leave this option off.

## Reporting

Report vulnerabilities privately through a
[GitHub security advisory](https://github.com/Kludex/python-multipart/security/advisories/new). Include a proof of
concept and the impact. If your report involves another parser, explain which security guarantee above is violated; a
difference in parsed output alone is not sufficient.
