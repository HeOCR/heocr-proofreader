"""Check rendered review marks in a windowless Mac web view."""

import sys
import time

import pytest

from heocr_proofreader import window


@pytest.mark.skipif(sys.platform != 'darwin', reason='Native Mac WebKit')
def test_doubtful_vowels_have_a_visible_dotted_underline_and_reset_on_repaint():
    appkit = pytest.importorskip('AppKit')
    webkit = pytest.importorskip('WebKit')
    from Foundation import NSDate, NSMakeRect, NSRunLoop

    def wait(done):
        deadline = time.monotonic() + 15
        while not done():
            assert time.monotonic() < deadline, 'WebKit timeout'
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.02))

    appkit.NSApplication.sharedApplication().setActivationPolicy_(appkit.NSApplicationActivationPolicyProhibited)
    config = webkit.WKWebViewConfiguration.new()
    config.setWebsiteDataStore_(webkit.WKWebsiteDataStore.nonPersistentDataStore())
    web = webkit.WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, 400, 200), config)
    assert web.window() is None
    web.loadHTMLString_baseURL_(window.page_html(), None)
    wait(lambda: not web.isLoading())
    result = []
    web.evaluateJavaScript_completionHandler_("""
        (() => {
          const word = button("", null, "word");
          word.append(el("bdi"));
          document.body.append(word);
          const token = {text: "שָׁלוֹם", mark: "soft", why: "reviewVowels"};
          paintWord(word, token, false);
          const style = getComputedStyle(word);
          const marked = style.textDecorationLine === "underline" && style.textDecorationStyle === "dotted"
                         && word.title === t("reviewVowels") && word.textContent === token.text;
          paintWord(word, {...token, mark: "", why: ""}, false);
          return marked && !word.title && getComputedStyle(word).textDecorationLine === "none";
        })()
    """, lambda value, error: result.append((value, error)))
    wait(lambda: result)
    assert result == [(True, None)]
