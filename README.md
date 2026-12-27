# Apnapan

Your voice, in their language. Apnapan helps you call family more, even when you and your grandmother don't share a language.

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
5. **It tells you when to call.** If a reply mentions a fall, pain or loneliness, it says "Call Nani today". Otherwise, the person you haven't talked to for longest comes first.
6. **You can say it yourself.** Each message is also written in English letters, so you can learn to say it.

Your relative needs no new app. If you have no reply yet, try the sample ones on each person's page. You can change the languages there too.

## Sarvam products used

| Step | Product |
| --- | --- |
| Your voice notes as clean text, with family names spelled right | Dictate (`/v2/dictate`) |
| Their replies and live talks as text, with language detection | Saaras (`saaras:v4`) |
| Everyday-style translation, 11 languages | Mayura (`mayura:v1`) |
| Translation for the other 12 languages | Sarvam Translate (`sarvam-translate:v1`) |
| Voice note in your own voice | Voice cloning (`/voices/clone`) |
| Live talks, and voice notes in a standard voice | Bulbul (`bulbul:v4-flash`) |
| "Say it yourself" in English letters | Transliterate |
| Reading a photo of a letter | Document AI (`sarvam-vision-v1`) |
| Deciding if a reply needs a call today | Sarvam Prism (`sarvam-prism`) |
| Follow-up questions and message ideas | Sarvam 105B (`sarvam-105b`) |
| Looking at a photo they sent, and stepping in when Sarvam 105B is busy | Token Factory (`gemma4`) |

**Languages.** Voice notes both ways: Bengali, English, Gujarati, Hindi, Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil, Telugu. Relatives can also speak or write Assamese, Bodo, Dogri, Kashmiri, Konkani, Maithili, Manipuri, Nepali, Sanskrit, Santali, Sindhi or Urdu; your messages to them go as text.

## Run it

You need Python 3.9 or newer. There is nothing to install.

- **Windows:** double-click `start.bat`, or run `python app.py --open`.
- **Mac or Linux:** run `python3 app.py --open`.

The first screen asks for a Sarvam API key, which you can create on [Indus](https://indus.sarvam.ai/).

## Put it online

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/DYNAMOatGHUB/apnapan-voice-notes)

Render's free plan is enough. Sign in, paste your Sarvam key in the `SARVAM_API_KEY` box, and apply.

Visitors can speak right away, to a made-up grandmother called Nani. Each visitor gets a separate family list, deleted after a day without use. To protect your credits, a visitor can make 30 requests a day, and all visitors together 120. You can change `APNAPAN_VISITOR_LIMIT` and `APNAPAN_DAILY_LIMIT` in Render's settings. The free server sleeps after 15 quiet minutes, and then the next visit takes a minute. To avoid that, the app visits itself every 10 minutes. Remove `APNAPAN_STAY_AWAKE` to let it sleep.

## How it works

```
browser (records, converts to 16 kHz WAV, splits into 28 s pieces)
   -> app.py (holds the key, saves to data/)
      -> sarvam.py -> Dictate -> Mayura -> voice cloning or Bulbul, Transliterate   your note
                   -> Saaras -> Mayura -> Prism, Sarvam 105B                        their reply
                   -> Document AI -> Mayura -> Prism, Sarvam 105B                   their letter
                   -> Gemma 4 on Token Factory -> Mayura -> Sarvam 105B             a photo they sent
                   -> Saaras -> Mayura -> Bulbul, and Sarvam 105B at the end        a live talk
```

## Privacy and safety

- **Only your voice is copied, and only if you choose it.** The copy is made from the recording you just made. No voice is saved, and your relative's voice is never copied.
- **Your key and notes stay with you.** The key is in `.env` and notes are in `data/`; git ignores both. Audio, photos and text go to Sarvam for processing. Unless you put it online, the server only answers pages opened on the same computer.
- **Live talks are not recorded.** Apnapan keeps a short summary and the questions for next time. Tell the other person before you start.
- **"Call today" is a nudge, not a medical tool.** It can miss things.

## Tests

`python -m unittest discover tests` runs the server against a stand-in for Sarvam, so it uses no credits.
