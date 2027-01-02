"""
Runs the real drainMpuFifo() from the firmware 07 sketch on this computer,
against a pretend MPU-6050 whose I2C reads can be cut short.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SKETCH = Path(__file__).resolve().parents[1] / "07_feature_streamer" / "07_feature_streamer.ino"

HARNESS = r"""
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <vector>
#define MPU_ADDR 0x68
static std::deque<uint8_t> fifo;            // the sensor's byte FIFO
static int cut = 0;                         // bytes lost by the next data read
static int lost_all = 0;                    // 1 = nothing arrives, 2 = bytes vanish but the read looks complete
static const int16_t TRUE_XYZ[3] = {188, 820, -1790};
static void sensorSample() { for (int16_t v : TRUE_XYZ) { fifo.push_back((uint16_t)v >> 8); fifo.push_back(v & 255); } }
struct FakeWire {
  int reg = 0; std::vector<uint8_t> in; std::vector<uint8_t> out;
  void beginTransmission(int) { out.clear(); }
  void write(int b) { out.push_back((uint8_t)b); }
  int endTransmission(bool) {
    if (!out.empty()) reg = out[0];
    if (out.size() == 2 && reg == 0x6A && (out[1] & 0x04)) fifo.clear();
    return 0;
  }
  size_t requestFrom(uint8_t, size_t n, bool) {
    in.clear();
    if (reg == 0x3A) in = {0};
    else if (reg == 0x72) in = {(uint8_t)(fifo.size() >> 8), (uint8_t)fifo.size()};
    else if (reg == 0x74) {
      if (lost_all == 2) { fifo.erase(fifo.begin(), fifo.begin() + cut); for (int i = 0; i < 2; ++i) sensorSample(); cut = 0; }
      size_t take = n - cut;
      for (size_t i = 0; i < take && !fifo.empty(); ++i) { in.push_back(fifo.front()); fifo.pop_front(); }
      if (lost_all == 1) in.clear();
      cut = 0; lost_all = 0;
    }
    return in.size();
  }
  int available() { return (int)in.size(); }
  int read() { if (in.empty()) return -1; int b = in.front(); in.erase(in.begin()); return b; }
} Wire;
static void delayMicroseconds(int) {}
struct Vib { long n = 0, wrong = 0; void addSample(float x, float y, float z) {
  const float k = 9.80665f / 2048.0f; ++n;
  if (std::abs(x - 188 * k) > .01f || std::abs(y - 820 * k) > .01f || std::abs(z + 1790 * k) > .01f) ++wrong; } } g_vib;
//FIRMWARE//
int main(int, char** argv) {
  const int lose = atoi(argv[1]); const int all = atoi(argv[2]);
  uint16_t ovf = 0, clip = 0;
  for (int block = 0; block < 157; ++block) {        // one 5 s window, ~6.4 samples per audio block
    for (int i = 0; i < 6 + (block % 5 < 2); ++i) sensorSample();
    if (block == 10) { cut = lose; lost_all = all; }
    drainMpuFifo(ovf, clip);
  }
  printf("%ld %ld %d\n", g_vib.n, g_vib.wrong, (int)ovf);
}
"""


@pytest.fixture(scope="module")
def drain(tmp_path_factory):
    if not shutil.which("g++"):
        pytest.skip("g++ is not installed")
    sketch = SKETCH.read_text(encoding="utf-8")
    start = sketch.index("static void mpuWrite(")
    end = sketch.index("// Configure: accel only")
    code = sketch[start:end] + re.search(r"static int drainMpuFifo\(.*?\n}\n", sketch, re.S).group(0)
    folder = tmp_path_factory.mktemp("fifo")
    (folder / "t.cpp").write_text(HARNESS.replace("//FIRMWARE//", code), encoding="utf-8")
    subprocess.run(["g++", "-std=c++17", "-o", folder / "t", folder / "t.cpp"], check=True)

    def run(lose, nothing_arrived=False):
        out = subprocess.run([folder / "t", str(lose), str(int(nothing_arrived))], capture_output=True, text=True, check=True)
        return [int(v) for v in out.stdout.split()]
    return run


def test_normal_window_reads_every_sample(drain):
    samples, wrong, resets = drain(0)
    assert (samples, wrong, resets) == (1006, 0, 0)


@pytest.mark.parametrize("lose", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("nothing_arrived", [False, True])
def test_a_cut_short_read_never_swaps_the_axes(drain, lose, nothing_arrived):
    samples, wrong, resets = drain(lose, nothing_arrived)
    assert wrong == 0
    assert resets == 1
    assert samples >= 985          # at most a few hundredths of a second is lost


@pytest.mark.parametrize("lose", [1, 2, 3, 4, 5])
def test_a_slip_the_read_did_not_report_is_caught_within_three_blocks(drain, lose):
    samples, wrong, resets = drain(lose, 2)
    assert resets == 1
    assert 0 < wrong <= 30         # about a tenth of a second, instead of the rest of the wash
