# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-only
"""Read-only SponsorBlock lookup, isolated from the YouTube client."""

from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
import json
from math import inf
from threading import Thread


MAX_RESPONSE_BYTES = 256 * 1024


def _finite_number(value):
    return type(value) in (int, float) and -inf < value < inf


def lookup(video_id, duration):
    if not isinstance(video_id, str) or not video_id or not _finite_number(duration) or duration <= 0:
        return []
    prefix = sha256(video_id.encode('utf-8')).hexdigest()[:5]
    path = '/api/skipSegments/{}?category=sponsor&actionType=skip'.format(prefix)
    # A direct, verified HTTPS connection never shares cookies, auth or proxy
    # settings with the YouTube session and does not follow redirects.
    try:
        connection = HTTPSConnection('sponsor.ajay.app', timeout=2)
        try:
            connection.request('GET', path)
            with connection.getresponse() as response:
                if response.status != 200:
                    return []
                body = response.read(MAX_RESPONSE_BYTES + 1)
        finally:
            connection.close()
        if len(body) > MAX_RESPONSE_BYTES:
            return []
        bucket = json.loads(body)
    except (OSError, HTTPException, ValueError, RecursionError):
        return []

    if not isinstance(bucket, list):
        return []
    intervals = []
    for video in bucket:
        if not isinstance(video, dict) or video.get('videoID') != video_id:
            continue
        segments = video.get('segments')
        if not isinstance(segments, list):
            continue
        for segment in segments:
            if (not isinstance(segment, dict) or segment.get('category') != 'sponsor'
                    or segment.get('actionType') != 'skip'):
                continue
            bounds = segment.get('segment')
            if not isinstance(bounds, list) or len(bounds) != 2:
                continue
            start, end = bounds
            submitted_duration = segment.get('videoDuration', 0)
            if (not _finite_number(start) or not _finite_number(end)
                    or not 0 <= start < end <= duration
                    or not _finite_number(submitted_duration) or submitted_duration < 0
                    or (submitted_duration and abs(submitted_duration - duration) > 1)):
                continue
            intervals.append((start, end))

    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            start, previous_end = merged.pop()
            end = max(end, previous_end)
        merged.append((start, end))
    return merged


class SponsorBlock(object):
    """One lookup per playback. Only the player monitor consumes results."""

    def __init__(self, video_id, duration):
        self._segments = []
        self._duration = duration
        self._lookup = Thread(target=self._fetch, args=(video_id,), daemon=True)
        self._lookup.start()

    def _fetch(self, video_id):
        self._segments = lookup(video_id, self._duration)

    def skip_target(self, position, duration):
        if (not _finite_number(position) or not _finite_number(duration)
                or abs(duration - self._duration) > 1):
            return None
        segments = self._segments
        for index, (start, end) in enumerate(segments):
            if start <= position < end <= duration:
                # Consume the interval even if Kodi cannot seek; rewind is manual.
                segments.pop(index)
                return end
        return None
