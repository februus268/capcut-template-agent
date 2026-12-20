# CapCut AI authoring

## Current workflow in Februus

1. In Studio choose **AI template**, then **AI image** or **AI video from one photo**. Februus selects the recording and prepares a draft with one 9:16 source portrait and a music track spanning the complete recording. Video plans record the reveal frame in `timeline.json`.
2. Import the Telegram ZIP as you would a standard draft. Use CapCut Desktop to upload the project to Space, then open it on Mobile under the same account.
3. Copy the model-specific prompt from the Telegram ZIP caption or its reply. The ZIP also contains `capcut_ai_handoff.json`. In a compatible Mobile AI Effects authoring flow, select the source photo, paste the prompt and generate only at an explicit 0-credit price. For video, use the planned After cue. Publish from CapCut when the eligible AI template task is available.

### Mobile AI Effects reports no internet connection

The error was reproduced in both a Space-synced draft and a new project created on Mobile. The separate AI Image tool worked in the same session. That isolates the symptom to the AI Effects workflow and leaves the network path, account access and the feature's service as possible causes.

1. On the iPhone, enable cellular access for CapCut in **Settings → Cellular**, then switch off Wi-Fi and try opening **Effects → AI effects** on one local portrait using 4G/5G. Pause any active VPN, DNS filter or ad blocker for the check. A successful load on cellular points to the original network path. Loading the menu is sufficient for this test. [CapCut connection troubleshooting](https://www.capcut.com/help/what-to-do-if-no-internet-connection-on-capcut)
2. If both networks fail, update CapCut from the App Store, close it fully, reopen it and clear the in-app cache. After confirming drafts are synchronized, refresh the sign-in if needed. [CapCut AI access troubleshooting](https://www.capcut.com/help/ai-function-not-working-after-login)
3. If only AI Effects still fails, send CapCut Support the screenshot, time, app and iOS versions, and results from both networks and the local one-photo test. Ask them to confirm AI Effects and the AI template authoring task for that account and region. Feature availability can vary by region, version and rollout. [CapCut effect availability](https://www.capcut.com/help/template-unavailable)

## Zero-credit Desktop reveal

Place portraits you can use in `input/portraits/` once. Run the legacy Desktop CLI. Februus selects an unused library portrait and a new eligible track, gets a 9router brief, detects the beat drop and writes a continuous audio excerpt, the frame-based plan, FCPXML and publishing text. Add an optional `--url` to use a specific song. Explicit hashtags are kept verbatim and in order.

```powershell
python main.py --auto-capcut-local --theme "Nhịp sống hằng năm" --hashtag "#namkiniem2026-2027" --hashtag "#tongluocnam2027"
```

### Run through CapCut Space

Install `requirements-capcut.txt` and use CapCut Desktop 10.0.7.4325 in English, a Windows display at 100% scaling, and Windows English OCR. Open the Projects screen in the account with access to the destination Space. Pass the exact Space name on the CLI. If Windows keeps Studio or the terminal in front, the runner flashes CapCut on the taskbar and waits up to 90 seconds for you to switch to it. Keep CapCut in front during editing.

```powershell
python main.py --auto-capcut-local --theme "Nhịp sống hằng năm" --hashtag "#namkiniem2026-2027" --hashtag "#tongluocnam2027" --space "Your Space name"
python main.py --run-capcut-desktop output/capcut_local_RUN --space "Your Space name"
```

The runner imports the original photo and audio through the desktop editor, cuts at the analyzed drop, adds Flash White and Zoom In and checks the saved timeline before attempting upload. A run is `READY_TO_PUBLISH` only after the draft is found in the selected Space. After an uncertain upload, a retry checks Space first to avoid duplicate submissions. Clicks are scoped to CapCut and the runner stops when a required control is missing or ambiguous. Slot selection and publishing stay in CapCut. The automated recipe currently covers single-portrait input.

For supplied media, choose **Upload** in Studio or use the CLI.

```powershell
python main.py --prepare-capcut-local input/portrait.jpg --audio input/sample.mp3 --theme "Beat drop reveal"
```

This command saves a 1080×1920 portrait, the full recording, publishing metadata and a 30 fps edit plan in `output/capcut_local_*/`. Use `--source-drop SECONDS` to supply a confirmed drop in the original recording or `--background PATH` to include optional original background media. The legacy Desktop UI runner accepts up to 20 seconds. Use the Studio ZIP workflow to import a full-length draft into CapCut Desktop.

Import the media through Desktop. Split the single portrait source at the plan’s cut frame and keep audio on its own track. Use only free timeline effects, transitions and motion. Check optional Auto cutout in the active Desktop build before using it. The command records `PREPARED_FOR_DESKTOP`. A single replaceable input, free effects and successful CapCut Space synchronization require verification before the draft can be labeled `READY_TO_PUBLISH`.

In the Desktop test, one source portrait was split at `00:00:04:00` over a 15-second audio track. B&W Comic ran on an independent track from the cut to the end, Flash White bridged the cut for 0.2 seconds, and the After clip used a 0.5-second Zoom In. The credit balance stayed at 194. **Post as template** exposed independent replacement toggles for both portrait segments, so the test did not establish one-photo replacement across the split. The draft stayed local.

The records below are from earlier generative authoring experiments.

Februus uses trend and beat analysis to prepare a 9:16 draft with a source portrait and an independent audio track. Both span the excerpt for the Space handoff. The Director writes the target edit prompt separately from the sample photo prompt. The `capcut_ai_handoff.json` carries the sample, prompt, suggested model and full-clip timing. Older handoffs may include a Desktop trim target. AI Video retains its Before/After and beat-drop timing in `timeline.json`. The `native_regeneration_verified` field defaults to `false`.

New AI Video runs prepare one reference photo and hold the After range with that photo until a CapCut video is available. The plan keeps the beat-drop frame and the entire recording. The handoff suggests a five-second Dreamina Seedance 1.0 Fast generation at 720p, 9:16. If the generated shot is shorter than the After range, hold its final frame through the music ending. Generate only at the explicit zero-credit price shown for the current request.

The Director selects a CapCut model before writing the prompt. Specify a supported model by name in the creative brief to request it. For image briefs that call for a poster, collage or explicit lettering, the default selection is GPT Image 2. Other image briefs use Seedream 4.3 by default. AI Video defaults to Dreamina Seedance 1.0 Fast. The selected model is listed first in the handoff, which also includes alternatives for availability checks.

## Desktop verification

In CapCut Desktop 10.0.7.4325, a new project was created with **Create project**. In **Media → Generate → AI image**, Seedream 4.3 generated a new 2K portrait at 9:16. The button showed **Free** and the balance stayed at 670 credits. Clicking the plus on the result added a native **AI media** clip and CapCut autosaved the draft.

With the clip extended to six seconds, the editor's **Post** entry displayed a message that videos made with AI Image or AI Video in that workflow could not be posted as templates. This check ended in the editor before submission.

The AI Video panel estimated 820 credits for Dreamina Seedance 2.5 at 10 seconds and 720p, and 440 credits for Seedance 2.5 Flash at 10 seconds and 720p. Both were inspected without generating. Treat these as observations for the selected settings and account. Check the price on the current request before generating.

The AI Video **Templates** gallery exposes a consumer flow. **Use AI template** loaded a sample photo and a prompt for an existing template and asked the user to replace the reference image. In the same editor, a custom prompt and one synthetic reference produced a five-second 9:16 video with **Dreamina Seedance 1.0 Fast** at 720p. The panel showed a zero-credit estimate and a one-use badge. The balance stayed at 670 credits, and the next request was priced at 15 credits.

Adding that result as **AI media** at `00:00:04:00` and opening **Post** triggered the same template restriction on the tested Desktop build. This verified image-to-video generation and beat placement. Authoring a reusable AI template remains pending, and nothing was published.

On the same build, the **Effects** library exposed **Video effects** and **Body effects**. Selecting the source photo in **Februus AI - Trend Beat Draft** exposed a separate clip-level **AI stylize → AI effects** inspector. It showed **CG I**, **Portrait I**, a prompt field, and a Generate button. The inspected panel had no video model selector or explicit zero-credit price. The photo's context menu also exposed **Generate video using selected media**, but linking that action to a replaceable template photo was not verified. The existing **AI media** segment in the draft still triggered the template restriction at **Post**. No new generation or publishing was performed during this inspection.

A newly created Desktop draft (`1217 (1)`) containing only one ordinary source photo reached both the replaceable-media selector and the final Post dialog. The dialog was inspected without publishing. This established the standard-template baseline for the same account, separate from native AI authoring.

On a follow-up with that local test draft, enabling **AI stylize → AI effects** on the sole photo unlocked **CG I**, **Portrait I**, a prompt, and **Generate**, with no explicit zero-credit price. With the toggle enabled and no generation, **Post as template** still showed the single photo and the ordinary **Advanced** settings for media crop, audio, flexible clip count and branded content. It exposed no control to bind the photo to an AI Video action. The editor's separate **Media → Generate → AI video** panel showed an estimated zero-credit offer for Seedance 1.0 Fast before a reference was supplied. Its **Add from library** dialog exposed generated assets and elements, without a reference to the timeline's replaceable slot. The offer was not used to repeat the already-tested media generation route. The visible balance remained at 670 and no template was posted.

The account's Desktop **Creator Center** exposed **Templates** and **Favorites**. The inspected screen had no equivalent of the **Create AI Template** task visible in the mobile recording.

### Full-clip image-effect draft trial

The updated Februus image path was exercised with the existing **Dân Chơi Real** excerpt (20.4 seconds, about 139.5 BPM) and one existing synthetic portrait. 9router was unreachable, so the trial used a locally written target-edit prompt. The Asset Builder produced a source-photo preview and ZIP with one source photo, one complete audio excerpt, a model-specific prompt and no second generated image. Importing the actual ZIP opened one image and one independent music track in CapCut Desktop. The draft's native timeline retained two tracks and 20.4 seconds per track.

On the imported 20.4-second photo, Desktop rejected enabling **AI stylize → AI effects** with the message `Clips need to be within 10 seconds to apply AI effects`. Temporarily shortening the photo to about four seconds enabled the feature. **Portrait I** exposed only Showcase prompts, and **CG I** accepted custom prompt text. Neither exposed a Free or zero-credit indication. GPT Image 2 was absent from this clip-level panel. No generation was submitted. Extending the photo back to the full audio duration was possible with the UI toggle still selected. **Post as template** then passed the sound check for this request and showed one eligible source clip, followed by the ordinary Post dialog. The cover remained the source photo and no AI creation task was displayed. The final dialog was cancelled, the draft was left open, and the balance remained 670 credits.

For a compatible AI authoring route, use the short photo at generation time, then extend the resulting clip to the selected audio duration as in the mobile recording. Confirm that the native effect continues to cover the extended clip after actual generation and that the same source remains replaceable. The observed Desktop limit applies to its tested **AI stylize** control; other models and platforms may differ.

Importing a new Februus authoring bundle on Desktop also confirmed one visible source photo and one continuous nine-second audio track, with the planned reveal at frame 120. The Post action reached CapCut's audio copyright check. CapCut flagged the test audio as subject to muting, so the check was cancelled and the original audio retained. The source-only draft is structurally ready for an eligible native AI authoring action, with the action and publishing access still unverified.

CapCut's [official creator publishing help](https://www.capcut.com/help/fail-to-post-or-export-templates) limits AI-effect template publishing to an official beta group. The [platform-specific publishing help](https://www.capcut.com/help/how-do-i-post-a-template) also notes Desktop support depends on the version. Native AI template access on the tested account remains unconfirmed.

## Mobile creator workflow observed in a screen recording

This recording is a reference for identifying an equivalent workflow on Desktop.

1. Use a target-look image to write the prompt. Describe the outfit, pose, framing, background and lighting. Set the prompt's identity and wardrobe rules according to whether the viewer supplies just the face or also the clothing.
2. Add a separate sample portrait to the mobile editor. This stands in for the viewer's replacement image. Open **Effects → AI Effects**, select the model, and use that sample portrait as the model input. The recording shows **GPT Image 2** in the image-model section and a separate video-model section.
3. Generate and keep the AI effect on the editable source clip. At `03:10`, the generated design appears at the start of the timeline while the clip thumbnails still show the original portrait. At `03:40`, a separate music track plays under the continuous photo. The creator also adds finishing effects.
4. At `04:43`, open **Đăng làm mẫu** and **Nhiệm vụ sáng tạo**. At `04:47`, the task appears as **Tạo mẫu AI – Xmas & New Year** with a **Liên kết** button. At `04:52`, the task is linked and the **Clip** section marks the original 20.6-second source portrait replaceable while the cover shows the generated AI design. This is the full-clip AI image effect workflow. Select an appropriate currently available AI task for the new trend.

The recording demonstrates the AI image authoring path reaching template creation. It does not show a viewer replacing the portrait, or verify the same authoring flow with a video model. Verify both with a second portrait before reporting native regeneration or automating publication preparation.

### Mobile viewer workflow reported by the project owner

1. Tap **Use template**. CapCut presents the replaceable media slots, with the number of slots set by the template.
2. Select a photo for each required slot and continue. CapCut processes the input and shows AI generation progress as a percentage.
3. Wait for the generated result, then use **Export**.

For a Februus AI Video template, the viewer should supply exactly one photo. Verify with a different portrait that the native result is a moving After scene using the new subject, the reveal still lands on the planned beat, and **Export** is available. The progress indicator is a useful checkpoint. The rendered result verifies that the replacement photo actually drives the AI action. The owner's description establishes the expected viewer interaction. Record a named template's test result separately from this description and from Desktop creator authoring access.

### Hello 2027 reference

The recording names the template **Hello 2027** and shows a cream-dress poster design with two views of the same person, one selected 20.6-second source clip, and an AI creation task. The first 1:50 establishes the source and target design roles; the source is selected as Image 1 inside GPT Image 2 at `01:50`. It shows template creation progress and a TikTok share composer. It does not show the public CapCut template page, a template ID, or the viewer-side replacement result.

Desktop Creator Center and a title search did not yield a verified match for that cover and account. Keep this reference as evidence for the creator-side sequence only. The similarly named **Lịch 2027** is a separate design. Its Desktop replacement test placed the portrait into the existing calendar frame.

### Public AI-labelled comparison on Desktop

**chào đón năm 2027** by **Thiên Kim6052** was marked AI and advertised one material and a ten-second runtime. Its original preview shows a moving person and a 2026-to-2027 reveal. On CapCut Desktop 10.0.7.4325, **Use template** opened one replaceable slot. Replacing it with a synthetic reference immediately filled the video layer with that same still. At 00:00:07:00 the original reveal was absent. No generation prompt or progress appeared, and the account balance stayed at 670 credits. The test changed only the local copy (`1218 (4)`).

**AI "Dance"** by **Andrea** also showed one material and a moving AI preview. On the same Desktop build, **Use template** created local copy `1218 (5)` with one 18.6-second replaceable clip. Replacing it with one synthetic portrait filled the entire clip with that still, including the frame at `00:00:10:00`. The dance was absent, no generation prompt or progress appeared, and the visible balance stayed at 670 credits. The public original was untouched.

The separate [P2V AI DANCE template by ItaBest](https://www.capcut.com/template-detail/P2V-AI-DANCE/7531744506488655165) lists one clip and a 15-second runtime. Its public **Use this template** link points to the web editor through sign-in. CapCut's [web template guide](https://www.capcut.com/create/capcut-web-editor-template-guide) says one-tap AI motion regeneration runs on the mobile app. This specific template still needs a mobile viewer test. Capture the generation price for the test request and verify that the motion uses the replacement portrait. Keep a successful mobile viewer result separate from proof of Desktop creator authoring access.

Treat an AI label, an AI-generated preview and a one-photo slot as discovery clues. Qualify a reusable AI template only when a different source photo produces a new moving or transformed result through CapCut's native action and preserves the intended scene. Mark plain slot replacement and untested client variants separately.

## Platform and account findings

Mobile is the only platform with evidence for the reusable AI authoring workflow investigated here. The owner supplied a mobile creator recording showing an AI creation task, and a [creator's independent account](https://note.com/nekodailife/n/n718d7649e30f?hl=en) reports publishing a template that animates a replacement photo through a separate mobile authoring entry. The public portion does not identify its exact menu and does not establish a minimum Creator level. CapCut's [publishing policy](https://www.capcut.com/help/fail-to-post-or-export-templates) identifies official beta enrollment as an exception to the AI-effect publishing restriction. A CapCut Pro badge and the standard **Post as template** dialog do not establish that eligibility. Desktop authoring remains unverified beyond the tested build and account.

For a mobile viewer comparison, use the exact [ai dance template by CAPCUT—NING](https://www.capcut.com/template-detail/ai-dance/7697566190985628959). Its CapCut listing confirms one input and a 9:16 frame. A [separately reported mobile walkthrough](https://seadanse.com/blog/talk-dirty-dance-ai-capcut-template) identifies that specific creator's template and describes generation after one photo. Treat it as a benchmark candidate. Verify the price in the app before generation, and confirm the result uses the newly supplied subject. For the authoring check, first look for the **Create AI Template** task shown in the supplied mobile video on the intended account. The general AI Lab can also open existing AI workflows, so seeing AI Lab alone does not verify publishing access.

CapCut documents [cross-device draft sync through Space](https://www.capcut.com/resource/capcut-desktop-tutorial). Test that handoff with a dedicated synthetic draft if mobile authoring access is available. Confirm that the source photo, audio and reveal survive the handoff and that the creator flow can bind the synced photo to a native action. Draft sync by itself has not been shown to transfer or confer reusable AI authoring capabilities.

## Historical Desktop-to-Mobile authoring experiments

### Desktop-to-Space trial

The next independent trial used the unused YouTube result `KmWX2zZef3A` (RAP VỀ TIKTOKER ĐAN THY, 130.43 BPM). The selected excerpt was 93.841–102.841 seconds, with its reveal planned at 4.000 seconds on the draft timeline. 9router was unreachable, so the test used a locally written prompt for Dreamina Seedance 1.0 Fast and an existing synthetic reference photo. Desktop opened the 9:16 draft with one nine-second photo and one nine-second audio track. Clip-level AI Stylize accepted the source duration; CG I and Portrait I did not show an explicit zero-credit price, and no native generation was submitted. The Effects search exposed ordinary video effects and no verified reusable image-to-video action.

The dedicated draft was named `Februus AI - Rap Dan Thy Space Test`. Desktop Projects → project context menu → Upload → the account's Space uploaded the 2.3 MB draft, and the Space project list showed its nine-second card. CapCut displayed a reminder that the project requires app version 8.1.0 or above. This confirms the Desktop-to-Space transfer of the staged source draft. Mobile access, native regeneration on a replacement photo, and Creator Task eligibility remain pending. The observed credit balance was 670 and no template was posted.

The creator subsequently opened the synced draft on Mobile. Cloud preview showed an error, but the Mobile editor opened the source photo and the independent `audio.wav` track successfully. **Effects → AI effects** showed a connection error. The creator reproduced that error in a new project created directly on Mobile with a photo, while other online services remained accessible. The exact cause of the AI Effects failure is unverified. The separate **AI Image** tool generated four images, and applying one added an independent four-second AI image after the original nine-second clip, extending the edit to 13 seconds while the audio remained nine seconds. Replacing the original portrait with a visibly different synthetic portrait changed the Before clip; the generated After clip still displayed the original person. The editor-level replacement therefore did not trigger regeneration in that workflow. Test the clip-bound AI Effects or the eligible Mobile AI Creator Task authoring interface before qualifying any reusable template behavior. No publishing was reported.

## Automation boundary

In a later creator-approved Desktop trial, **AI Stylize → AI effects → CG I** accepted a custom prompt on the local nine-second source clip. CapCut reached 98% and stayed there through repeated checks, with no result available to apply. The visible balance was 670 before and during processing. This run did not verify effect retention, regeneration from a replacement photo, or publishing eligibility.

On reopening the same draft, the CG I controls were available again without a rendered result. Enabling **Style** displayed a notice about migrating presets to **Video effects** and **Body effects**, followed by a CapCut permission prompt to upload photos for styling. After the creator handled the prompt, the zero-credit **Cyber Future** and **Doll** presets both failed to apply to the nine-second trial clip. CapCut displayed `Couldn't apply Style. Try again later.` No new AI result was synced or posted.

A fresh Desktop project (`1219`) used **Media → Import → From device** to bring in the same reference portrait. The timeline contained one clip at exactly `00:00:04:00`. With the same custom prompt in **AI Effects → CG I**, CapCut still displayed only **Generate** and no explicit zero-credit price. No request was submitted in the control project. This establishes that direct UI import and a four-second clip did not expose a zero-credit offer on the tested build and account. The test did not measure whether they would change the render outcome.

- Use the existing Februus workflow to discover the trend, prepare the prompt, suggest a model and place the reveal on the beat.
- Treat **Media → Generate → AI image or AI video → Add to timeline → Post** as blocked for template authoring on the tested build. Reserve further generation attempts for a route that supports authoring a reusable AI input.
- Keep native regeneration pending until an authoring workflow demonstrably links the replaceable input photo to an AI action. A one-time replacement test can qualify that workflow for automation. Keep routine production runs focused on generating the draft and leave publishing to the creator.
- For AI Video, qualify a native authoring flow with one replaceable photo as the source for the clip and its image-to-video action. Replace that photo and verify that CapCut generates a new moving clip at the planned reveal, with the music and edit timing intact. A package containing stills is an illustrative draft.
- Any future generation automation must check the current request for an explicit free or zero-credit price and leave the final Post and confirmation to the creator.
