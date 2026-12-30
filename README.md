# cc-usage-sink

A small loopback server that keeps the usage events Claude Code exports, and a report that adds them up by
query source and model.

## Why

Claude Code makes more requests than the ones you type. It summarises, compacts, suggests and classifies in
the background. On my machine those side requests did not appear in the session transcripts; the
OpenTelemetry events were the only place I could count them. Each event carries a `query_source`, so the
report can say which kind of request used what.

That is an observation from one machine running Claude Code 2.1.334, not a documented contract.

## What it keeps, and what it drops

The sink works from an allowlist:

- four event types: `api_request`, `api_error`, `tool_result`, `tool_decision`;
- a fixed set of fields: model, token counts, the cost estimate, durations, query source, tool name,
  decision, status and a few more. The full list is at the top of the script.

Everything else is dropped before it reaches the disk. That includes prompts, responses, tool inputs and
account identity, even if an exporter setting starts sending them later.

It listens on 127.0.0.1 only. It refuses a request whose `Host` is not the loopback address, and any request
with an `Origin` header, so a web page in your browser cannot write to it.

## A real session

This is the output of a script that prints each command and then runs it. The payload is made up. It carries
a prompt and an e-mail address so you can see them disappear.

```
$ cc-usage-sink & sleep 1
$ grep -c 'my prompt\|me@example.org' payload.json     # the payload carries a prompt and an e-mail
2
$ curl -s -X POST -H 'Content-Type: application/json' --data @payload.json http://127.0.0.1:43180/v1/logs; echo
{}
$ cat events/*.jsonl
{"t": 1796238884000, "event": "api_request", "attrs": {"model": "example-model", "query_source": "compact", "input_tokens": 1200, "output_tokens": 300, "cost_usd": 0.0123}, "version": "2.1.0"}
$ cc-usage-report
last 1 day(s): 1 requests

query_source                     model                         req  share   cache_read cache_write       out
compact                          example-model                   1 100.0%            0           0       300
```

## Install

Two Python files with no dependencies. Copy `cc-usage-sink` and `cc-usage-report` to a directory in your
`PATH`.

1. Start the sink. [`systemd/cc-usage-sink.service`](systemd/cc-usage-sink.service) is a user unit you can
   copy to `~/.config/systemd/user/`.
2. Tell Claude Code to export to it: merge the `env` block of
   [`settings.example.json`](settings.example.json) into `~/.claude/settings.json`. These are the settings on
   my machine.
3. Use Claude Code, then run `cc-usage-report --days 7`.

| Variable | Default | Meaning |
|---|---|---|
| `CC_USAGE_PORT` | 4318 | port on 127.0.0.1 |
| `CC_USAGE_DIR` | `~/.local/state/cc-usage` | one `.jsonl` file per UTC day; empty means the default |
| `CC_USAGE_KEEP_DAYS` | 30 | older day files are removed when the sink starts; other files are left alone |

## Tests

The same lint and tests run on GitHub on every push: see [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

`python3 test_cc_usage_sink.py` starts the real sink on a free port in a throwaway directory and sends it
made-up payloads. This is its real output:

```
test_a_body_of_exactly_the_maximum_size_is_accepted (__main__.Sink.test_a_body_of_exactly_the_maximum_size_is_accepted) ... ok
test_a_file_exactly_at_the_cutoff_is_kept (__main__.Sink.test_a_file_exactly_at_the_cutoff_is_kept) ... ok
test_a_file_just_past_the_cutoff_is_removed (__main__.Sink.test_a_file_just_past_the_cutoff_is_removed) ... ok
test_a_missing_content_length_is_treated_as_zero (__main__.Sink.test_a_missing_content_length_is_treated_as_zero) ... ok
test_a_record_time_of_zero_is_not_a_time (__main__.Sink.test_a_record_time_of_zero_is_not_a_time) ... ok
test_a_request_for_another_host_is_refused (__main__.Sink.test_a_request_for_another_host_is_refused) ... ok
test_a_request_from_a_web_page_is_refused (__main__.Sink.test_a_request_from_a_web_page_is_refused) ... ok
test_a_usage_event_is_stored_with_its_usage_fields (__main__.Sink.test_a_usage_event_is_stored_with_its_usage_fields) ... ok
test_an_address_with_a_query_string_or_a_slash_is_stored_too (__main__.Sink.test_an_address_with_a_query_string_or_a_slash_is_stored_too) ... ok
test_an_argument_it_does_not_know_is_an_error_not_a_one_day_report (__main__.Sink.test_an_argument_it_does_not_know_is_an_error_not_a_one_day_report) ... ok
test_an_empty_directory_setting_means_the_default_for_the_report (__main__.Sink.test_an_empty_directory_setting_means_the_default_for_the_report) ... ok
test_an_empty_directory_setting_means_the_default_not_the_current_folder (__main__.Sink.test_an_empty_directory_setting_means_the_default_not_the_current_folder) ... ok
test_an_unreadable_observed_time_does_not_cost_the_whole_batch (__main__.Sink.test_an_unreadable_observed_time_does_not_cost_the_whole_batch) ... ok
test_array_values_are_decoded_recursively (__main__.Sink.test_array_values_are_decoded_recursively) ... ok
test_broken_json_is_refused (__main__.Sink.test_broken_json_is_refused) ... ok
test_days_can_be_given_with_an_equals_sign (__main__.Sink.test_days_can_be_given_with_an_equals_sign) ... ok
test_files_inside_the_keep_window_are_kept (__main__.Sink.test_files_inside_the_keep_window_are_kept) ... ok
test_files_the_sink_did_not_write_are_never_removed (__main__.Sink.test_files_the_sink_did_not_write_are_never_removed) ... ok
test_help_prints_the_usage_and_no_report (__main__.Sink.test_help_prints_the_usage_and_no_report) ... ok
test_kvlist_values_are_kept (__main__.Sink.test_kvlist_values_are_kept) ... ok
test_metrics_and_traces_are_accepted_and_dropped (__main__.Sink.test_metrics_and_traces_are_accepted_and_dropped) ... ok
test_non_ascii_values_are_written_as_utf8 (__main__.Sink.test_non_ascii_values_are_written_as_utf8) ... ok
test_odd_values_do_not_stop_the_report (__main__.Sink.test_odd_values_do_not_stop_the_report) ... ok
test_old_files_are_removed_at_start (__main__.Sink.test_old_files_are_removed_at_start) ... ok
test_other_events_are_dropped (__main__.Sink.test_other_events_are_dropped) ... ok
test_text_and_identity_never_reach_the_disk (__main__.Sink.test_text_and_identity_never_reach_the_disk) ... ok
test_the_event_name_prefix_is_accepted (__main__.Sink.test_the_event_name_prefix_is_accepted) ... ok
test_the_observed_time_is_used_when_the_record_time_is_missing (__main__.Sink.test_the_observed_time_is_used_when_the_record_time_is_missing) ... ok
test_the_record_time_is_turned_into_milliseconds (__main__.Sink.test_the_record_time_is_turned_into_milliseconds) ... ok
test_the_report_adds_up_requests_by_source_and_model (__main__.Sink.test_the_report_adds_up_requests_by_source_and_model) ... ok

----------------------------------------------------------------------
Ran 30 tests in 1.838s

OK
```

## Limits

- **`cost_usd` is Claude Code's own estimate.** On a subscription it is a weight for comparing rows, not
  money you were charged. The report's share column is built on it.
- **Old files are removed only at start.** A sink that runs for months without a restart keeps everything.
- **There is no authentication.** Any process on the machine can post events to the port.
- **Event and field names can change** with Claude Code versions. An unknown event is dropped without a
  message, so a rename would look like silence.
- **Metrics and traces are accepted and thrown away.** Only log events are stored.
- **A cost or a count that is not a number is added as 0**, without a message; the request still counts. A record with no
  time of its own gets the time it arrived.
- **The report reads whole files.** It is fine for a month of one person's use; it was not built for more.
- The tests run on my machine (Python 3.12, Ubuntu 24.04) and on GitHub's ubuntu-24.04 runner. With a real Claude
  Code it has run on one machine only, with version 2.1.334.

## Licence

MIT. See [LICENSE](LICENSE).

Fernando Gutiérrez Pardo
