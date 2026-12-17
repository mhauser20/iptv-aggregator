# stream-testing Specification

## Purpose
Know which streams work and how good they are (resolution, frame rate, codecs, bitrate), without exceeding the connection limits providers enforce.

## Requirements

### Requirement: ffprobe health check
The system SHALL test a stream with ffprobe, sending the stream's or source's User-Agent and headers, with a configurable timeout, and record status (`ok`/`dead`), width, height, fps, video/audio codec, bitrate, check time and error.

#### Scenario: Working stream
- **WHEN** ffprobe finds an audio or video track
- **THEN** status is `ok`, the failure count resets and media details are stored

#### Scenario: Failing stream
- **WHEN** ffprobe errors, times out or finds no audio/video
- **THEN** status is `dead`, the error is stored and the failure count increments

### Requirement: Connection limits
The system SHALL never run more concurrent tests against one source than its `max_connections`, and no more than `test_workers` in total.

#### Scenario: One-connection provider
- **WHEN** a source has `max_connections` 1 and many streams are queued
- **THEN** its streams are tested one at a time

### Requirement: Test scheduling and scopes
The system SHALL test streams of enabled channels every `test_interval_hours` (0 disables) and on demand, with scopes: enabled channels, all streams, untested streams, one channel, one stream. Least recently checked streams go first.

#### Scenario: Interval reached
- **WHEN** `test_interval_hours` has passed since the last scheduled run
- **THEN** streams of enabled channels are tested

### Requirement: Best-stream ranking
The system SHALL order a channel's streams by: user preference, then status (ok, untested, dead), then recent failures, then height, then fps, then source priority.

#### Scenario: Higher resolution wins
- **WHEN** a channel has a working 1080p stream and a working 720p stream
- **THEN** the 1080p stream is played
