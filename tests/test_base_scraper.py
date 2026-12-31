import unittest
from unittest.mock import Mock, patch

import httpx

from src.config import Settings
from src.scrapers.base import BaseScraper, NotModifiedError, SourceBlockedError


def _scraper() -> BaseScraper:
	settings = Mock(spec=Settings)
	settings.user_agent = "test-agent"
	settings.request_timeout_seconds = 20
	return BaseScraper(settings)


@patch("src.scrapers.base.time.sleep")
class RequestWithBackoffTimeoutTests(unittest.TestCase):
	def test_retries_after_timeout(self, _sleep):
		ok = httpx.Response(200, request=httpx.Request("GET", "https://example.test"))
		with patch(
			"src.scrapers.base.httpx.request",
			side_effect=[httpx.ReadTimeout("The read operation timed out"), ok],
		) as request:
			response = _scraper().request_with_backoff("GET", "https://example.test", max_retries=1)

		self.assertIs(response, ok)
		self.assertEqual(request.call_count, 2)

	def test_raises_timeout_when_retries_exhausted(self, _sleep):
		with patch(
			"src.scrapers.base.httpx.request",
			side_effect=httpx.ReadTimeout("The read operation timed out"),
		) as request:
			with self.assertRaises(httpx.ReadTimeout):
				_scraper().request_with_backoff("GET", "https://example.test", max_retries=2)

		self.assertEqual(request.call_count, 3)

	def test_403_raises_immediately_without_retry(self, sleep):
		blocked = httpx.Response(403, request=httpx.Request("GET", "https://example.test"))
		with patch("src.scrapers.base.httpx.request", return_value=blocked) as request:
			with self.assertRaises(SourceBlockedError) as ctx:
				_scraper().request_with_backoff("GET", "https://example.test", max_retries=2)

		self.assertEqual(request.call_count, 1)
		self.assertEqual(ctx.exception.status_code, 403)
		self.assertIsNone(ctx.exception.retry_after)
		# Only the jitter sleep before the single attempt, no backoff.
		self.assertEqual(sleep.call_count, 1)
		self.assertLessEqual(sleep.call_args.args[0], 1.8)

	def test_429_carries_retry_after(self, _sleep):
		limited = httpx.Response(
			429, headers={"Retry-After": "120"}, request=httpx.Request("GET", "https://example.test")
		)
		with patch("src.scrapers.base.httpx.request", return_value=limited) as request:
			with self.assertRaises(SourceBlockedError) as ctx:
				_scraper().request_with_backoff("GET", "https://example.test", max_retries=2)

		self.assertEqual(request.call_count, 1)
		self.assertEqual(ctx.exception.status_code, 429)
		self.assertEqual(ctx.exception.retry_after, 120)

	def test_conditional_headers_sent_and_304_raises(self, _sleep):
		url = "https://example.test/api"
		key = str(httpx.URL(url, params={"a": "1"}))
		scraper = _scraper()
		scraper.validators = {key: {"etag": '"abc"', "last_modified": "Wed, 01 Jan 2026 00:00:00 GMT"}}
		not_modified = httpx.Response(304, request=httpx.Request("GET", url))
		with patch("src.scrapers.base.httpx.request", return_value=not_modified) as request:
			with self.assertRaises(NotModifiedError):
				scraper.fetch_json(url, params={"a": "1"})

		headers = request.call_args.kwargs["headers"]
		self.assertEqual(headers["If-None-Match"], '"abc"')
		self.assertEqual(headers["If-Modified-Since"], "Wed, 01 Jan 2026 00:00:00 GMT")

	def test_no_validator_headers_when_off_or_not_get(self, _sleep):
		url = "https://example.test/api"
		ok = httpx.Response(200, json={}, request=httpx.Request("GET", url))
		off = _scraper()
		with patch("src.scrapers.base.httpx.request", return_value=ok) as request:
			off.request_with_backoff("GET", url)
		self.assertNotIn("If-None-Match", request.call_args.kwargs["headers"])
		self.assertIsNone(off.validators)

		on = _scraper()
		on.validators = {str(httpx.URL(url)): {"etag": '"abc"'}}
		with patch("src.scrapers.base.httpx.request", return_value=ok) as request:
			on.request_with_backoff("POST", url, json_payload={"x": 1})
		self.assertNotIn("If-None-Match", request.call_args.kwargs["headers"])

	def test_validator_key_keeps_url_query(self, _sleep):
		url = "https://example.test/api?a=1"
		scraper = _scraper()
		scraper.validators = {}
		ok = httpx.Response(200, headers={"ETag": '"q"'}, json={}, request=httpx.Request("GET", url))
		with patch("src.scrapers.base.httpx.request", return_value=ok):
			scraper.request_with_backoff("GET", url)
		self.assertEqual(list(scraper.validators), [url])

	def test_validators_saved_after_200(self, _sleep):
		url = "https://example.test/api"
		key = str(httpx.URL(url))
		scraper = _scraper()
		scraper.validators = {}
		ok = httpx.Response(
			200, headers={"ETag": '"v2"', "Last-Modified": "Thu, 02 Jan 2026 00:00:00 GMT"},
			json={}, request=httpx.Request("GET", url),
		)
		with patch("src.scrapers.base.httpx.request", return_value=ok):
			scraper.request_with_backoff("GET", url)
		self.assertEqual(
			scraper.validators, {key: {"etag": '"v2"', "last_modified": "Thu, 02 Jan 2026 00:00:00 GMT"}}
		)

		# Only present headers are stored; a response with neither leaves the entry alone.
		bare = httpx.Response(200, json={}, request=httpx.Request("GET", url))
		with patch("src.scrapers.base.httpx.request", return_value=bare):
			scraper.request_with_backoff("GET", url)
		self.assertEqual(scraper.validators[key]["etag"], '"v2"')

		only_etag = httpx.Response(200, headers={"ETag": '"v3"'}, json={}, request=httpx.Request("GET", url))
		fresh = _scraper()
		fresh.validators = {}
		with patch("src.scrapers.base.httpx.request", return_value=only_etag):
			fresh.request_with_backoff("GET", url)
		self.assertEqual(fresh.validators, {key: {"etag": '"v3"'}})


class PageLimitTests(unittest.TestCase):
	def test_default_is_one_page(self):
		self.assertEqual(_scraper().page_limit(), 1)

	def test_full_read_goes_deeper(self):
		scraper = _scraper()
		scraper.max_pages = 3
		scraper.full_read_max_pages = 12
		scraper.full_read = True
		self.assertEqual(scraper.page_limit(), 12)
		scraper.full_read = False
		self.assertEqual(scraper.page_limit(), 3)

	def test_without_full_read_depth_both_read_max_pages(self):
		scraper = _scraper()
		scraper.max_pages = 3
		for full_read in (True, False):
			scraper.full_read = full_read
			self.assertEqual(scraper.page_limit(), 3)


class ParseAvailableFromTests(unittest.TestCase):
	def test_lives_on_base_scraper(self):
		parse = BaseScraper.parse_available_from
		self.assertEqual(parse("Beschikbaar vanaf 01-02-2027"), "2027-02-01")
		self.assertEqual(parse("Beschikbaar vanaf 1 november 2026"), "2026-11-01")
		self.assertEqual(parse("Direct beschikbaar"), "Direct beschikbaar")
		self.assertIsNone(parse(None))


if __name__ == "__main__":
	unittest.main()
