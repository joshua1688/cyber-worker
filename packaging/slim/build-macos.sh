#!/usr/bin/env bash
# 精简版 OpenCV 和 PyAV（macOS，当前机器的芯片架构）：只编项目用到的部分，打成 wheel 放到 packaging/slim/dist/。
#   OpenCV 4.13.0（4.14 和 5.0 的缩放在某些尺寸会把进程搞崩）：core / imgproc / imgcodecs（PNG、JPEG、WebP）/ video / highgui（Cocoa），不带视频读写和 FFmpeg
#   FFmpeg 8.0：全部原生解码器、格式、滤镜；外部库只有 dav1d（AV1 解码）和系统自带的 VideoToolbox / AudioToolbox /
#               SecureTransport（rtmps）；不带 x264 / x265 / AV1、VP9 编码库（H.264 编码用 VideoToolbox）
#   PyAV 18.1.0：链接上面的 FFmpeg，用 delocate 把库收进 wheel
# 编译工具（CMake、Ninja、Meson、pkgconf、delocate）装在工作目录里的独立环境，不动系统。
# 用法：packaging/slim/build-macos.sh [工作目录，默认 ~/cyber-worker-data/slim-build]
set -euo pipefail

OPENCV=4.13.0
FFMPEG=8.0
DAV1D=1.5.1
PYAV=18.1.0
PYTHON=3.11
export MACOSX_DEPLOYMENT_TARGET=${MACOSX_DEPLOYMENT_TARGET:-12.0}

HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${1:-$HOME/cyber-worker-data/slim-build}
DIST=$HERE/dist
JOBS=$(sysctl -n hw.ncpu)
mkdir -p "$WORK" "$DIST"
cd "$WORK"

# ---- 编译工具 ----
[ -x tools/bin/python ] || uv venv -q --python $PYTHON tools
uv pip install -q --python tools/bin/python cmake ninja meson pkgconf numpy cython setuptools wheel delocate
export PATH=$WORK/tools/bin:$PATH
export PKG_CONFIG=$WORK/tools/bin/pkgconf
PY=$WORK/tools/bin/python

fetch() { [ -f "$2" ] || curl -fsSL -m 900 -o "$2" "$1"; }
fetch https://github.com/opencv/opencv/archive/refs/tags/$OPENCV.tar.gz opencv-$OPENCV.tar.gz
fetch https://ffmpeg.org/releases/ffmpeg-$FFMPEG.tar.xz ffmpeg-$FFMPEG.tar.xz
fetch https://downloads.videolan.org/pub/videolan/dav1d/$DAV1D/dav1d-$DAV1D.tar.xz dav1d-$DAV1D.tar.xz
fetch "$($PY -c "import json,urllib.request as u;print([x['url'] for x in json.load(u.urlopen('https://pypi.org/pypi/av/$PYAV/json'))['urls'] if x['packagetype']=='sdist'][0])")" av-$PYAV.tar.gz
for f in opencv-$OPENCV.tar.gz av-$PYAV.tar.gz; do tar xzf $f; done
for f in ffmpeg-$FFMPEG.tar.xz dav1d-$DAV1D.tar.xz; do tar xJf $f; done

# ---- OpenCV ----
rm -rf build-cv && mkdir build-cv
(cd build-cv && cmake ../opencv-$OPENCV -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
  -DBUILD_LIST=core,imgproc,imgcodecs,video,highgui,python3,python_bindings_generator -DBUILD_opencv_python3=ON -DPYTHON3_LIMITED_API=ON \
  -DPYTHON3_EXECUTABLE=$PY -DPYTHON3_NUMPY_INCLUDE_DIRS="$($PY -c 'import numpy;print(numpy.get_include())')" \
  -DPYTHON3_INCLUDE_DIR="$($PY -c 'import sysconfig;print(sysconfig.get_paths()["include"])')" \
  -DPYTHON3_LIBRARY="$($PY -c 'import os,sysconfig as s;print(os.path.join(s.get_config_var("LIBDIR"),s.get_config_var("LDLIBRARY")))')" \
  -DWITH_FFMPEG=OFF -DWITH_GSTREAMER=OFF -DWITH_AVFOUNDATION=OFF -DWITH_TIFF=OFF -DWITH_OPENEXR=OFF -DWITH_OPENJPEG=OFF \
  -DWITH_JASPER=OFF -DWITH_IMGCODEC_HDR=OFF -DWITH_IMGCODEC_SUNRASTER=OFF -DWITH_IMGCODEC_PXM=OFF -DWITH_IMGCODEC_PFM=OFF \
  -DWITH_AVIF=OFF -DWITH_JPEGXL=OFF -DWITH_GDCM=OFF -DWITH_TESSERACT=OFF -DWITH_OPENCL=OFF -DWITH_PROTOBUF=OFF \
  -DWITH_EIGEN=OFF -DWITH_OPENVINO=OFF -DWITH_QT=OFF -DWITH_VTK=OFF -DWITH_ITT=OFF -DWITH_IPP=OFF \
  -DBUILD_PNG=ON -DBUILD_JPEG=ON -DBUILD_WEBP=ON -DBUILD_ZLIB=ON -DBUILD_TESTS=OFF -DBUILD_PERF_TESTS=OFF \
  -DBUILD_EXAMPLES=OFF -DBUILD_DOCS=OFF -DBUILD_JAVA=OFF -DBUILD_opencv_apps=OFF >/dev/null && ninja -j$JOBS opencv_python3)
rm -rf cv-pkg && mkdir -p cv-pkg/cv2
cp -R build-cv/python_loader/cv2/* cv-pkg/cv2/
strip -x -o cv-pkg/cv2/cv2.abi3.so build-cv/lib/python3/cv2.abi3.so
echo 'BINARIES_PATHS = [] + BINARIES_PATHS' > cv-pkg/cv2/config.py
echo 'PYTHON_EXTENSIONS_PATHS = [LOADER_DIR] + PYTHON_EXTENSIONS_PATHS' > cv-pkg/cv2/config-3.py
cat > cv-pkg/pyproject.toml <<TOML
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"
[project]
name = "opencv-python-headless"
version = "$OPENCV.0+slim"
requires-python = ">=$PYTHON"
dependencies = ["numpy"]
[tool.setuptools]
packages = ["cv2", "cv2.mat_wrapper", "cv2.misc", "cv2.utils"]
[tool.setuptools.package-data]
cv2 = ["*.so", "*.py"]
TOML
# 带二进制的包：标成当前平台的 wheel
(cd cv-pkg && $PY -c "
import setuptools, sys
from setuptools.dist import Distribution
Distribution.has_ext_modules = lambda self: True
sys.argv = ['setup.py', 'bdist_wheel', '--py-limited-api', 'cp311', '-d', '$DIST']
setuptools.setup()" >/dev/null)

# ---- dav1d（静态库，并进 FFmpeg） ----
(cd dav1d-$DAV1D && rm -rf build && meson setup build --buildtype=release --default-library=static \
  -Denable_tools=false -Denable_tests=false --prefix=$WORK/deps >/dev/null && ninja -C build install >/dev/null)

# ---- FFmpeg ----
export PKG_CONFIG_PATH=$WORK/deps/lib/pkgconfig
(cd ffmpeg-$FFMPEG && (make distclean >/dev/null 2>&1 || true) && ./configure --prefix=$WORK/ffmpeg-out \
  --enable-shared --disable-static --disable-programs --disable-doc --disable-debug \
  --enable-avdevice --disable-indevs --disable-outdevs --disable-autodetect \
  --enable-videotoolbox --enable-audiotoolbox --enable-securetransport --enable-zlib --enable-libdav1d --enable-network \
  --pkg-config=$PKG_CONFIG --install-name-dir='@rpath' --extra-ldflags="-Wl,-headerpad_max_install_names" >/dev/null \
  && make -j$JOBS >/dev/null && rm -rf $WORK/ffmpeg-out && make install >/dev/null)

# ---- PyAV ----
export PKG_CONFIG_PATH=$WORK/ffmpeg-out/lib/pkgconfig LDFLAGS="-Wl,-headerpad_max_install_names"
rm -rf av-$PYAV/build av-wheel && uv build -q --wheel --python $PYTHON -o av-wheel av-$PYAV
DYLD_LIBRARY_PATH=$WORK/ffmpeg-out/lib delocate-wheel -w "$DIST" av-wheel/av-*.whl

ls -la "$DIST"
