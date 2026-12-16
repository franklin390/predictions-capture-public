# Changelog

## Unreleased

- Initial public edition of the read-only capture, projection, detection,
  evidence and local dashboard pipeline.
- Public documentation describes configuration, data boundaries, limitations
  and reproducible local use. Example classification labels require human
  review and do not express a legal conclusion.
- Initialize the projection checkpoint for fresh databases and report a
  nonzero exit status when projection fails for either source.
- Serialize projection workers and track each response atomically, including
  successful 2xx responses and out-of-order transaction commits.
- Preserve observation timestamps, track no-match states, anchor evidence to
  the detected snapshot, and avoid collisions between evidence filenames.
- Prevent the application role from updating raw tables, and correct latest
  classification filters and cross-source pagination.
- Add the MIT license and citation metadata for Franklin Ferreira.
- Serialize detection runs per database so an older pass cannot finish last.
- Track unsupported responses by mapping version and reconsider them when a
  new projector is added, without reprojecting already supported responses.
- Replace historical coverage numbers in the capabilities page with a link to
  local observability and correct the current-detections SQL examples.
- Run integration tests in a uniquely marked disposable Compose project; add
  an independently tested public-response reconstruction tool and guide.
