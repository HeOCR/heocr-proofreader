from heocr_proofreader.window import page_html


def test_book_import_has_a_live_status_in_the_library():
    html = page_html()
    library = html.split('id="welcome"', 1)[1].split("</main>", 1)[0]
    assert '<p id="opening-book" class="quiet" role="status"></p>' in library


def test_first_session_hints_are_attached_to_the_controls_they_describe():
    html = page_html()
    for control, hint in (("welcome-open", "book-file-types"), ("public-domain", "domain-hint"),
                          ("text", "reading-hint")):
        tag = html.split(f'id="{control}"', 1)[1].split(">", 1)[0]
        assert f'aria-describedby="{hint}"' in tag
        assert f'id="{hint}"' in html
    assert 'id="save-book" type="submit"' in html


def test_book_actions_keep_their_label_when_the_icon_is_shown():
    html = page_html()
    for button, label in (("undo", "undo"), ("note", "pageNote")):
        action = html.split(f'id="{button}"', 1)[1].split("</button>", 1)[0]
        assert f'data-title="{label}"' in action
        assert '<span class="book-action-icon" aria-hidden="true">' in action
        assert f'data-t="{label}">' in action


def test_updates_are_in_settings_and_the_book_title_opens_details():
    html = page_html()
    start = html.split('id="welcome"', 1)[1].split('</main>', 1)[0]
    settings = html.split('id="settings-dialog"', 1)[1].split('</dialog>', 1)[0]
    assert 'id="updates-ask"' not in start and 'id="updates-ask"' in settings
    assert 'id="edit-book-title"' in html and 'id="book-details"' in html
    assert 'id="donation-offer"' not in start
