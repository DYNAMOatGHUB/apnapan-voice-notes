# Apnapan

Your voice, in their language. Apnapan helps you call family more, even when you and your grandmother don't share a language.

**Try it: https://apnapan-qdir.onrender.com** (no sign-in, on a phone or a computer)

**Watch it: [the 90-second demo video](https://x.com/Dynamo_OO7/status/2137793613459591656)** (the voices in it are made with Sarvam)

Built for the Sarvam Year-End Hackathon, track: **Call Family More**.

![Four screens: a voice note in Hindi in your own voice, a reply marked as important, a live talk with two buttons, and the home screen saying "Call Nani today"](docs/screens.png)

*Screens with sample notes.*

## The problem

Many of us grew up in one language while our grandparents speak another. Calls get short, then rare: we can't say much, and we forget what they told us last time.

## What it does

1. **You speak** in your language, or type. Apnapan makes a voice note in theirs, in your own voice, ready to share on WhatsApp. It leaves out the "um"s and false starts.
2. **They reply** with a normal voice note, or a handwritten letter. You choose the file or photo, and read it in your language. If they send a picture, Apnapan says what it shows and what you could ask about it.
3. **You talk live.** In the same room, or on a call with your phone on speaker, take turns: Apnapan says your words in their language and shows you theirs.
4. **It remembers.** From a reply or a live talk, it picks out what to ask next time, such as "How did the knee checkup go?" On the next call, one tap asks it for you.
5. **It tells you when to call.** Grandparents say "I slipped, but don't worry" and change the subject. If a reply mentions a fall, an illness or loneliness, even in passing, Apnapan says "Call Nani today". Otherwise, the person you haven't talked to for longest comes first.
6. **You can say it yourself.** Each message is also written in English letters, so you can learn to say it.

Your relative needs no new app. If you have no reply yet, try the sample ones on each person's page. You can change the languages there too. **Larger text**, at the top of the page, makes everything easier to read for older eyes.

## Sarvam products used

| Step | Product |
| --- | --- |
| Your voice notes as clean text, with family names spelled right | Dictate (`/v2/dictate`) |
| Their replies and live talks as text, with language detection | Saaras (`saaras:v4`) |
| Translation into respectful, everyday words without mixed-in English, 11 languages | Sarvam 105B (`sarvam-105b`) |
| Checking that a translation says the same, and deciding if a reply needs a call today | Sarvam Prism (`sarvam-prism`) |
| Translation for the other 12 languages, and a second opinion when Prism has doubts | Sarvam Translate (`sarvam-translate:v1`) |
| Showing you what they will hear, translated back, and "Say it yourself" in English letters | Sarvam 105B |
| Voice note in your own voice | Voice cloning (`/voices/clone`) |
| Live talks, and voice notes in a standard voice, with voices made for each language | Bulbul (`bulbul:v4-flash`) |
| Reading a photo of a letter | Document AI (`sarvam-vision-v1`) |
| Follow-up questions, message ideas, and looking at a photo they sent | Token Factory (`gemma4`) |

**Languages.** Voice notes both ways: Bengali, English, Gujarati, Hindi, Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil, Telugu. Relatives can also speak or write Assamese, Bodo, Dogri, Kashmiri, Konkani, Maithili, Manipuri, Nepali, Sanskrit, Santali, Sindhi or Urdu; your messages to them go as text.

## Run it

You need Python 3.9 or newer. There is nothing to install.

- **Windows:** double-click `start.bat`, or run `python app.py --open`.
- **Mac or Linux:** run `python3 app.py --open`.

The first screen asks for a Sarvam API key, which you can create on [Indus](https://indus.sarvam.ai/).

## Put it online

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/DYNAMOatGHUB/apnapan-voice-notes)

Render's free plan is enough. Sign in, paste your Sarvam key in the `SARVAM_API_KEY` box, and apply.

Visitors can speak right away, to a made-up grandmother called Nani. Each visitor gets a separate family list, deleted after a day without use. To protect your credits, a visitor can make 30 requests a day, and all visitors together 120. The page shows how many tries are left. You can change `APNAPAN_VISITOR_LIMIT` and `APNAPAN_DAILY_LIMIT` in Render's settings. The free server sleeps after 15 quiet minutes, and then the next visit takes a minute. To avoid that, the app visits itself every 10 minutes. Remove `APNAPAN_STAY_AWAKE` to let it sleep.

## How it works

```
browser (records, and makes the sound small enough to upload quickly on a slow connection)
   -> app.py (holds the key, cuts long recordings into 28 s pieces, saves to data/)
      -> sarvam.py -> Dictate -> translator -> voice cloning or Bulbul     your note
                   -> Saaras -> translator -> Prism, Gemma 4               their reply
                   -> Document AI -> translator -> Prism, Gemma 4          their letter
                   -> Gemma 4                                              a photo they sent
                   -> Saaras -> translator -> Bulbul, and Gemma 4 at the end   a live talk

translator: Sarvam 105B -> Prism: "Does the translation say the same as the note?"
            in doubt -> Sarvam 105B once more -> still in doubt -> Sarvam Translate
```

A wrong day or a wrong dose matters more than a clumsy sentence, so translations are checked before anyone hears or reads them, in both directions. Prism compares the meaning, and code looks for lost numbers, added lines, words left in English, and a Nani who became a Dadi (the other grandmother). You see how sure Prism is and, for your own messages, what they say translated back. If Prism is less than 93% sure, Apnapan warns you. Up to three words, such as "Thank you!", are the exception: Prism is less sure about those even when they are right, so the bar is 50%.

## How well it works

We sent 160 everyday notes through it with the real Sarvam: 16 notes about doses, flight times, money and pickles, each in 10 Indian languages. (29 December 2026)

- 156 of Sarvam 105B's first translations passed Prism's check, which means that Prism was at least 93% sure. The other 4 passed on the second try. One of their first tries had turned Saturday into Sunday, and another one mango pickle into gooseberry pickle.
- To test the check itself, we changed one detail of each note, such as a day, a dose or who does what, and kept the translation. Prism noticed 159 of the 160 mistakes. The one it missed swaps yesterday and tomorrow, which are the same word in Punjabi. So read the message translated back before you share it.
- We also translated 100 replies into English. 92 passed the first time and 5 the second time. The other 3 get a warning on the page. One of them had turned a grandfather into a grandmother.
- Very short notes are the hardest. For "Thank you!" in Telugu, 105B once answered that it had received no voice note. Prism was 3% sure, so Sarvam Translate took over. We tried 4 short notes in 10 languages, and all 40 came out right in the end.
- A translation and its check usually take less than half a second together.
- The 12 languages without a voice go through Sarvam Translate, and Prism compares the message translated back. We tried one note: "Did you take your medicine today? I'm coming to see you on Sunday." In Manipuri, "Sunday" came back as "the 10th", and in Kashmiri and Santali, "take" came back as "give". Prism was at most 29% sure of these three and at least 97% sure of the other nine, so the page shows a warning for exactly those three. Sarvam Translate can't be told who a message is for, so "I miss you" in Urdu still uses the familiar "you". Replies in these languages are not checked.
- For "Call today", we wrote 40 new replies in 9 languages. Prism noticed 19 of the 20 where someone plays a problem down, such as "I fell down the stairs yesterday, but don't worry". It marked 1 of the 20 ordinary ones by mistake: a back that hurt a little after gardening.

## Privacy and safety

- **Only your voice is copied, and only if you choose it.** The copy is made from the recording you just made. No voice is saved, and your relative's voice is never copied.
- **Your key and notes stay with you.** The key is in `.env` and notes are in `data/`; git ignores both. Audio, photos and text go to Sarvam for processing. Unless you put it online, the server only answers pages opened on the same computer.
- **Live talks are not recorded.** Apnapan keeps a short summary and the questions for next time. Tell the other person before you start.
- **"Call today" is a nudge, not a medical tool.** It can miss things.

## Tests

`python -m unittest discover tests` runs the server against a stand-in for Sarvam, so it uses no credits.
