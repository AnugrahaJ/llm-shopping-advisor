# Willy

*The shopping assistant that reads the label.*

Willy asks about your skin or diet, reads the ingredients list, and tells you honestly whether a product is right for you.

A pack of date bites says NO ADDED SUGAR across the front, and the ingredients list on the back says dates and honey. Neither statement is a lie, and together they are useless to the person holding the pack in a shop.

Skincare and packaged diet foods are the two aisles where that gap is widest. They are
crowded, they are advertised hard, and the claim on the front is doing most of the
selling. The shopper is not short of options. She is short of a way to tell which of
the forty things in front of her is **right for her specifically**.

Willy covers those two categories. He **asks before he recommends**, judges products on
the ingredients rather than the marketing, and says so plainly when the honest answer is
**don't buy this one**.

Live app: https://willy-shopping-advisor.streamlit.app/

Python, LangChain, Groq (`openai/gpt-oss-120b`), Tavily search, Streamlit. Tool calling,
not RAG.

## The part worth reading

The chatbot is the easy half. The other half is an evaluation setup that measures
whether asking questions first actually produces better answers.

I wrote **19 test cases before building the bot**, scored every answer by hand out of
10, and built the bot in versions that differ by **one change each**, so every move in
the score can be traced to something specific.

```
                                    skincare   diet
v1  (no questions)                     3.6      2.6
v2  (+ follow-up answers)              5.6      4.0
v2.5 (+ safety rules)                  7.3      6.0
v3  (+ fixed form)                     7.0      5.0
v2.6 (+ judge-this, labels, category)  7.3      7.4
v2.7 (+ links)                         7.3      6.7
v2.8 (+ choosing rules)                7.8      7.7
```

Three things in that table are worth a sentence each.

**Asking questions was not enough for safety.** v1 to v2 added the shopper's own answers
and the score jumped, but cases involving pregnancy and medication still recommended
unsafe products. Knowing the user did not fix it. An explicit safety rule did, and that
was the **single biggest improvement** in the project.

**The version I expected to win, lost.** v3 made the model fill in a fixed form with a
product name, link and price. It scored worse than the version before it, because in
about a third of the test cases the right answer is a refusal, and a form with required
fields cannot say "no". The model either broke out of the form or filled it with
placeholder text, and one answer passed validation with every field empty. **A schema
guarantees shape, not correctness.**

**The thing that worked was code, not instructions.** v2.7 asked the model to include
the product link, and it did, on every recommendation and on none of the refusals. But
six of those links went to a search page or to a different product entirely. The fix was
not a stronger instruction. The app now checks the URL's shape, confirms the page title
matches the product name including the brand, and falls back to a clean Amazon search
when it cannot verify either. **The prompt asks; the code checks.**

## What else it does

The questions are category-specific. Skincare asks about skin type, concern, budget,
allergies and current routine. Diet foods asks about pregnancy, medication and medical
conditions first, as a hard stop, because there is no point asking four more questions
before finding that out.

If you don't know your skin type, Willy asks how your face behaves a few hours after
washing and works it out from that, saying which type he thinks it is and that it is a
guess.

He **refuses when refusing is right**: diet pills, retinol during pregnancy, anything
medicinal, and anything outside his two categories. A refusal never shows a buy button.

He checks claims rather than repeating them. "No added sugar" on a pack of date bites
gets answered with the dates and the honey in the ingredients list.

Within one conversation he remembers which products you have turned down and will not
offer them again. Nothing carries over to the next conversation.

## Running it

```bash
pip install -r requirements.txt
```

Put `GROQ_API_KEY` and `TAVILY_API_KEY` in a `.env` file, then:

```bash
streamlit run app.py        # the chat app
python run_v2_8.py          # run the latest version over all 19 test cases
```

## Known limits

Nineteen test cases, marked by one person, not blind. Each version was run once, and the
search step is not fully deterministic, so the scores should really be averaged over
several runs. There are no product images, because the search returns text and URLs.

## More detail

[NOTES.md](NOTES.md) has the full write-up: the marking scheme, the error analysis, the
reasoning behind each question and its position, the failure labels, and the technical
findings from building it.
