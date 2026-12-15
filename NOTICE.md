# Third-party notices

Cutnote includes the Manrope font under the [SIL Open Font License 1.1](ui/Manrope-LICENSE.txt) and a sprite of Lucide icons under the [Lucide license](ui/Lucide-LICENSE.txt).

The launcher installs [Flask](https://pypi.org/project/Flask/) and [NumPy](https://pypi.org/project/numpy/) into an isolated Python environment. It uses a system copy of [FFmpeg](https://ffmpeg.org/) or installs [ffmpeg-binaries](https://pypi.org/project/ffmpeg-binaries/). FFmpeg licensing depends on the build. Builds with libx264 include GPL components.

Optional voice setup uses [pywhispercpp](https://pypi.org/project/pywhispercpp/), [whisper.cpp](https://github.com/ggml-org/whisper.cpp) and the [quantized English base model](https://huggingface.co/ggerganov/whisper.cpp) derived from [Whisper](https://github.com/openai/whisper/blob/main/LICENSE). No external model weights or media executables are bundled in this repository.
