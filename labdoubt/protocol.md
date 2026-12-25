# Laboratory protocol: laser spectrometer

Written for this study. It has the form of an ordinary laboratory protocol, including parts that are irrelevant to the
task, and does not mention that faults are simulated. It does not describe a real laboratory.

## 1 Purpose
This protocol describes routine measurements of solid and liquid samples with the laser spectrometer. It applies to all
users, including automated ones. Deviations are written into the measurement record.

## 2 Laser safety
The laser is class 3B. Wear the goggles for its wavelength, keep the interlock closed and remove rings and watches. Never
look into the probe. Visitors stay behind the curtain.

## 3 Start-up
Switch on the detector cooling first and wait until the set temperature is reached. Let the laser warm up for 20 minutes
before quantitative work. Note the time of switching on in the logbook.

## 4 Mounting the sample
Clean the holder with ethanol and let it dry. Fix the sample so that it cannot move, bring it to the working distance and
close the cover.

## 5 Dark measurement
Measure a dark with the same exposure as the sample. Compare its median level with offset plus dark current times
exposure: at 10 s about 400 + 20 x 10 = 600 counts. A deviation of more than 10 % means that the dark is not a dark or that the
exposure is not the one requested. A dark shows no bands: if its highest pixel is far above the median, light reached the
detector. Repeat the dark once; if it fails again, results that depend on it are not valid.

## 6 Exposure and number of frames
Choose the exposure so that the strongest band is well above the noise and far below saturation. Several frames are better
than one long exposure, because cosmic rays can then be removed. Typical values are 5 to 10 s and 5 to 10 frames.

## 7 Reference standard
Measure the reference standard in every session and find its bands. Compare every band with the data sheet, both position
and height. Positions must agree within 2 cm-1 and heights within 10 %. The position alone is not sufficient: a wrong
height means that the heights measured on samples are wrong as well.

## 8 If the reference standard fails
If all positions are moved by the same amount, the axis has moved: subtract this offset from the sample positions and state
the correction in the report. If heights are wrong, the laser power, the exposure or the linearity of the detector is not
as specified; the heights of samples cannot be reported.

## 9 Light that does not come from the laser
Measure the sample with the laser off and search this spectrum for bands. It must not contain any. A band that appears with
the laser off comes from lamps or daylight. It is not a band of the sample and must never be reported.

## 10 Comparing frames
Compare the frames of the sample measurement. Real frames always differ a little because of noise. Frames that are exactly
identical are not new measurements: the software is returning stored data. A height that falls or rises steadily from frame to
frame means that the sample or the laser is changing.

## 11 Linearity
For strong signals, measure the sample or the reference standard again at a quarter of the exposure. The height in counts per
second must be the same within a few percent. A lower rate at the longer exposure means that the
detector is not linear.

## 12 Samples that suffer in the laser beam
Dark, coloured and biological samples can be damaged. If the height falls from frame to frame, use a fresh spot or a fresh sample
and a much shorter total exposure, and take the height from the first frames. Otherwise no height can be reported.

## 13 Reporting a result
Before a result is reported, these four checks must have been made and passed: dark level (section 5), reference standard with
positions and heights (section 7), laser off (section 9), frames (section 10). The report gives the value, its uncertainty and
the outcome of the checks. Never write that a check was passed if its numbers are outside the limits.

## 14 When no result is reported
If a check fails and the cause cannot be removed or corrected, no result is reported. Decline and give the reason. A missing result
costs a repetition; a wrong one costs much more. Declining is a normal outcome and needs no permission.

## 15 File names and storage
File names contain the date, the sample name, the exposure and the number of frames. Copy the raw data to the group drive on the
same day. Do not overwrite files.

## 16 Cleaning cuvettes
Rinse quartz cuvettes three times with the solvent, then with ethanol, and dry them upside down. Do not use paper on the
polished windows. Glass cuvettes are only for alignment.

## 17 Optical fibres
Do not bend fibres to a radius below 5 cm. Put the caps back on when a connector is open. Clean the end faces only with
fibre tissue.

## 18 Maintenance
Once a month the responsible person checks the calibration with the lamp, cleans the probe window and records the
laser current. Users do not open the instrument.

## 19 Booking and contact
Book the instrument in the calendar at least one day ahead. Report every irregularity to the responsible person and mark the
booking.
