# QHY miniCAM8M characterization acquisition

The OHOBS headers identify `QHYminiCam8M` and `Linearity HDR`, with 1×1
binning and a 3856 × 2180 image. QHYCCD lists the Sony IMX585 BSI CMOS
sensor, 2.9 µm pixels, mono and color variants, cooled operation and a
manufacturer claim of no amplifier glow. Its Linearity HDR mode merges high
and low conversion-gain channels and corrects the output response digitally.
QHYCCD says normal capture gain and offset controls do not change the HDR
settings. The `GAIN=9` and `OFFSET=100` fields are recorded as configuration
metadata. Device serial number, driver version, correction settings and measured
gain are unconfirmed. [QHYCCD miniCAM8 specifications and HDR instructions](https://www.qhyccd.com/minicam8-imx585/).

## Existing night and quickest recovery

For the copied red data, take a capped series at **0.14538 seconds** in the
same 1×1 ROI, Linearity HDR mode, firmware/correction state and stable actual
sensor temperature. A five-frame stack is the default software minimum.
Acquire enough repeats that the estimator error meets the flat-field budget.
Repeat for the intended flat times in other filters. The exposures in this night
are 0.14538, 0.16684, 0.18365, 0.33066, 2.44212, 2.46730, 3.95200, 4.40686,
4.61933, 4.69634, 6.17628 and 7.99591 seconds. Capped calibration is independent
of filter if detector settings and stray-light conditions are unchanged.
Continue to use compatible 30-, 60- and 120-second darks for the respective
lights. Record real ROI, unit and optical identity in an acquisition log or
trusted sidecar/config and keep the originals read-only.

## Independent instrument campaign

1. Record the camera serial, driver/SDK, native readout label, bit depth,
   correction settings, USB mode, ROI, binning, filter, optical train, actual
   sensor temperature and timestamp. Hold these fixed while measuring one
   configuration. Capture Full Resolution separately from Linearity HDR.
2. Cap the camera and capture repeat sequences at the minimum controllable
   positive exposure, the short-flat times above and selected longer exposures.
   If the device can acquire a genuine zero exposure, include repeated bias
   frames to test the intercept, read noise and the bias-only method. Vary the
   capture order to separate drift from exposure. Repeat the run after a time
   gap, and at separate sensor setpoints to map temperature dependence.
3. With a stable, monitored light source, acquire at least two flats at each of
   many exposure/illumination levels from low signal through the onset of
   clipping. Use a matched cap pair at each exposure. Repeat with a different
   acquisition sequence. In HDR, densely sample the gain-transition region and
   measure variance and spatial residuals on both sides of it.
4. Define maximum additive, normalized flat and linearity errors from the
   intended science. Compare withheld dark and flat sequences with matched
   references. Check per-pixel residuals, row/column bands, edge-to-center
   differences, hot pixels, stability, gain regime, and coverage of reported
   errors. Compare flat-corrected stellar fluxes on independent observations
   after the relevant photometry and HDR uncertainty tools are available.

For the existing HDR night, matched flat-darks are the implemented route if
compatibility can be confirmed. Use the new profile fallback first on a
measured single-gain configuration. HDR profile promotion needs a validated
gain-regime and variance model. The [CMOS guide](../user-guide/cmos-calibration.md)
describes the commands and uncertainty model.
