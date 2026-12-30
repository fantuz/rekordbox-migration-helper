# Interface translations

The interface supports English, German, French, Italian, Spanish, Greek, Polish, Czech, Russian, Japanese, Arabic, European Portuguese and Brazilian Portuguese. Choose a language in the header. The browser remembers it where local storage is available; otherwise the choice lasts for the page session. Initial selection uses a supported browser language, with English as the fallback. No translation service or internet connection is used.

Controls, short guidance, confirmations, accessibility labels and offline-explorer controls use the same bundled catalogue. So do the titles and progress texts of the progress dialog, including counts such as files checked so far, which the application sends as a catalogue key with its numbers. Routine pages use technical wording. Import/export and destructive-cleanup confirmations retain explicit scope and backup instructions. Longer procedures are in collapsed help or the Documentation page, which reads the project's bundled Markdown. Full documentation, legal text and raw diagnostics currently retain their source language, usually English. Native file-picker controls and operating-system dialogs follow the browser or operating-system language.

The browser checks visit every sidebar destination in German, open populated History and Intelligence reports and verify a failed background task. They fail on missing message keys. A missing track title uses a translated placeholder. A saved title that happens to match the placeholder stays unchanged.

The tests in `test_user_messages.py` check literal errors across server modules, including multiline calls, conflicts and cloud provider messages. New user instructions need a catalogue entry in every language. Container and packet probes and internal result codes have a separate, explicit diagnostic list. A diagnostic with no catalogue key can appear in its original language under a translated technical detail label. The spelling check includes server diagnostics.

## Preserve the source data

Track titles, artists, albums, genres, playlists, comments, cue labels, file paths and user-defined colour meanings are data. They are never looked up in a translation dictionary. A song titled “Unknown” remains “Unknown” in every interface language. Format identifiers, database fields, API values, output filenames and JSON keys remain stable. Display formatting uses the selected locale; grouping identities and saved values remain independent of it.

In the image, Library bubbles is split by saved genre tag in the English interface. The tags シティポップ, طرب and Λαϊκά keep their saved spelling and script in the bubbles and the legend.

![Library bubbles in English, split by Saved genre tag, with twelve genre bubbles including シティポップ, طرب and Λαϊκά and a legend listing each saved tag with its track count](screenshots/library-bubbles-genres.png)

Switching language refreshes views without submitting edit forms. Pending uploads or mutations finish first. Unsaved form values, filters and open editor panels are retained. The audio player bar is left as it is: it redraws itself in the new language, and its seek bar and focus keep up with what you do while the views reload. The offline explorer carries all language resources and remains usable without the application. CSV headings follow its displayed table; source metadata remains unchanged and spreadsheet-formula protection still applies.

## Contributing translations

`static/locales.json` is the shared catalogue. English message strings identify interface messages; each entry supplies `de`, `fr`, `it`, `es`, `el`, `pl`, `cs`, `ru`, `ja`, `ar`, `pt-PT` and `pt-BR`. An optional `en` value can improve English wording without changing a message identifier. Update the message and its translations together, keeping terminology technical and concise.

- Keep every named placeholder, including `{count}` and `{slot0}`, exactly once where required. Slots represent existing controls, links or emphasized text; they are not HTML to be translated.
- Translate plain text only. Do not introduce markup, links, scripts, filenames or changed format identifiers.
- Keep product names and the documented English rekordbox menu commands recognizable. Cue labels, saved genres and other source metadata are outside the catalogue.
- Use native language names in the selector. Do not use country flags as language identifiers.
- Check narrow layouts, long labels, disabled controls and sensitive confirmations. Native-speaker review is welcome; automated checks establish structural correctness, not linguistic perfection.

To report an awkward, misleading or untranslated control, include the language (including `pt-PT` or `pt-BR`), the page, the label and what it should mean. Avoid including library filenames or metadata in screenshots. Product names, file formats and raw metadata are intentionally unchanged.

New languages can be added to the supported-language registry after their catalogue and browser checks are complete. Missing messages fall back to English at runtime, while CI rejects incomplete supported-language catalogues. See [contributing](../CONTRIBUTING.md) and [Unicode/input tests](UNICODE-INPUTS.md).

## Regional selection and writing direction

Portuguese (Portugal) and Portuguese (Brazil) have separate catalogue entries and selector options. Browser preferences such as `pt-BR` select Brazilian Portuguese; bare `pt` and other Portuguese regions fall back to European Portuguese. An explicitly saved choice takes precedence. Japanese and Arabic regional preferences select `ja` and `ar` respectively. Language changes also update the document language and direction.

Arabic uses right-to-left navigation and text flow in the live application and offline exports. Local font fallbacks support Arabic shaping and Japanese text without downloading fonts. Paths, code, numeric inputs and timeline coordinates retain their appropriate direction. Mixed-script metadata and interpolated values are isolated without modifying the stored or copied characters. The bundled Markdown guides are in English and retain left-to-right flow, even when the interface and the Documentation navigation are localized.

The image shows DJ insights in Arabic. The sidebar is on the right and the results table is mirrored, with the track column on the right. Track titles and artists stay in their saved Latin script. The screenshot predates 1.8.0: genre family names, such as Techno and Other / unmapped, are still in English there and are translated now.

![DJ insights in Arabic, right to left: the sidebar on the right with DJ تحليلات selected, the results card كل المقاطع المطابقة with a mirrored table of synthetic tracks, and the play distribution panel توزيع التشغيل on the left](screenshots/dj-insights-arabic-rtl.png)

The next image shows the Workflow map in Japanese at phone width. Long labels wrap inside their buttons.

![Workflow map in Japanese at phone width: the title ワークフロー図, the introduction card with the 元データ解析ツール and XML と ZIP をインポート buttons, and the first step heading 1 入力](screenshots/workflow-map-japanese-phone.png)

Translations cover the shared web-interface catalogue, including guidance and accessibility text; they do not translate the full Markdown documentation. Native-speaker corrections are welcome through the translation issue template, especially for DJ terminology. CI checks catalogue completeness, placeholder preservation, regional selection, direction changes and browser rendering; these checks are not a substitute for linguistic review.
