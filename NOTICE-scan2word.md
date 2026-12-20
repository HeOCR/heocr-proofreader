# scan2word (Boris Segal): the Ben-Yehuda Word export

The "Export to Word in Ben-Yehuda format" button of HeOCR Proofreader (`src/heocr_proofreader/export/_benyehuda.py`) is
adapted from **scan2word**, a browser tool by **Boris Segal**, a Project Ben-Yehuda volunteer, that turns a scan into a Word
file that follows the Project Ben-Yehuda digitisation rules. The rules (paragraphs by the source, real Word footnotes,
reading order of columns, no running heads or page numbers, poetry stanzas and printed line numbers, joined end-of-line
hyphenation, uniform quotation marks, gershayim, maqaf and dashes, Rashi script, bold, captions on a green background,
right-to-left text) and the way the Word file is put together come from his code. All of the part of his tool that talks
to Gemini is left out: the input here is heocr's reading as the proofreader corrected it.

His code is released under the MIT licence, and so is this adaptation:

    MIT License

    Copyright (c) 2026 Boris Segal (scan2word)
    Adapted by the HeOCR maintainers.

    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
    documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
    rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
    persons to whom the Software is furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
    Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
    WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
    COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
    OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
