# Reference audio

Place reference recordings you have permission to use here. WAV is recommended.
Use one speaker, clean audio and an exact UTF-8 transcript.

The default server profile expects study_voice.wav and cooking_voice.wav in this folder,
with corresponding study_voice.txt and cooking_voice.txt in ../speaker_profiles/.
Copy ../speaker_profiles/voices.example.json to voices.json and adjust paths as needed.
Private recordings, transcripts and the active profile are excluded from Git.

Recording preparation, training and comparison tools are maintained in the separate
mindmate-lab repository. Existing local inputs and outputs remain at their original paths.
The standalone smoke test uses the upstream bundled reference unless --prompt-audio is supplied.
