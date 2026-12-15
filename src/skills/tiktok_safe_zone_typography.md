# TikTok safe-zone typography

Render a single editorial text block in the lower center of the 1080×1920 canvas.

- Use the project safe rectangle from x=120 to x=900 and y=1200 to y=1500, measured from the top-left corner. Center the visible type near x=510 and y=1350. Reserve the right edge for action buttons and the bottom for captions.
- Leave at least 36 px of interior padding for the shadow and up to 5% zoom in the MP4 preview. Give the lyric halo additional room. Measure actual glyph bounds with Pillow before placing the block.
- Set type at 48–56 px, wrap at word boundaries, and use at most three lines. Prefer a single line when it fits.
- Use Quicksand Bold for `hook_only`. Set warm off-white type in a frosted pill with 24 px corners and a faint 1 px border. Highlight one word in gold or peach.
- Use Lora Bold Italic for `lyric_vibe`. Set pastel-blue type with 1 px letter spacing and a wide, soft drop shadow. Feather any extra darkening into the background.
- For timed lyrics, remove speaker arrows and sound labels such as `[âm nhạc]` before rendering. Keep the original cue timing. Measure whole words and reuse the same line breaks in the preview and CapCut. Use pastel-blue italic type with a soft shadow and a short rise at each cue, with an editable text track in CapCut.
- Use uppercase Be Vietnam Pro Bold in cyber-yellow over a dark angled tag for text-bearing action overlays. Respect intentional blanks in every archetype.
- Measure the luminance behind the type. Increase backdrop opacity for bright scenes and target 4.5:1 contrast for the text and accent. Use Segoe UI Bold, Georgia Italic, or Arial Bold as installed font fallbacks.
- Report the slot if the text cannot fit at the minimum type size. Keep the full line readable in the resulting PNG and preview.

These coordinates are a conservative project layout for left-to-right text. Actual UI coverage varies with caption length, placement, and interactive elements. [TikTok safe-zone guidance](https://ads.tiktok.com/resources/help/article/tiktok-auction-in-feed-ads)
