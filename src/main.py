#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Wit.ai -> SRT Transcriber
- Input: any audio/video file
- Normalizes to 16kHz WAV
- VAD segmentation (webrtcvad)
- Sends chunks to Wit.ai
- Outputs .srt and .json
"""
import os, sys
from transcriber import transcribe_with_wit

def main():
    import argparse
    ap = argparse.ArgumentParser(description="Wit.ai -> SRT transcriber")
    ap.add_argument("input", help="path to media file (wav/mp3/mp4)")
    ap.add_argument("--srt", help="output srt path")
    ap.add_argument("--json", help="output json path")
    args = ap.parse_args()

    srt_path, json_path = transcribe_with_wit(args.input, args.srt, args.json)
    print("Done. Files written:", srt_path, json_path)

if __name__ == "__main__":
    main()
