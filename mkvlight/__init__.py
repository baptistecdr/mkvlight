"""Re-encode UHD Blu-ray remuxes into light 4K releases with NVEncC, keeping Dolby Vision, HDR10+ and HDR10.

Pipeline, per file:
  probe     read the file (mediainfo, mkvmerge -J, dovi_tool), detect black bars and
            measure how many bits the film needs (short constant-quality samples)  -> Source
  plan      choose the tracks, the HDR options and the bitrate (pure, no I/O)    -> Plan
  apply     run NVEncC, check the result, then hand it to mkvpropre

Modules, each depending only on the ones above it:
  config     defaults: sizes, quality, languages, HDR primaries
  model      Source, VideoInfo, AudioTrack, SubtitleTrack... (what a remux contains)
  tools      running the external tools
  crop       black bar detection
  bitrate    sample encodes, and the bitrate <-> size arithmetic
  probe      file -> Source
  plan       Source -> Plan
  apply      Plan -> encode, checks, mkvpropre
  cli        command line
"""

__version__ = "0.1.0"
