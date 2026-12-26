#!/bin/env python3

"""
==============================================================================
Script Name:    saberdaq-h5proc.py
Description:    Processes HDF5 output from saberdaq HDF5Writer module.
                Runs pulse identifications to extract reduced quantities, and writes them
                to a ROOT TTree ("events"), one entry per event, with per-channel arrays.

Author:         Suerfu
Created on:     2025-05-17
Last Modified:  2025-06-29

Usage:
    saberdaq-h5proc.py [-f] [-c CH [CH ...]] -i input1.hdf5 [input2.hdf5 ...] -o output.root

    -f  overwrite the output file if it exists
    -c  indices (not hardware IDs) of the channels to process (default: 0)

Processing, per event and channel:
    1. Raw-waveform quantities (min/max, fraction above mid-range, pre/post-trigger mean and std).
    2. Baseline finding (pyradet BaselineFinder) on the pre- and post-trigger regions; the waveform
       is then baseline-subtracted and inverted to positive polarity.
    3. Noise rejection based on overshoot and FAMR.
    4. Primary pulse search near the trigger, then a secondary pulse search after it
       (pyradet PulseFinder), with height, integral, length, timing and AWMT of each.

Note:
    Input files are processed in order of their start timestamp.
    Each file is assigned a configuration ID and a run ID derived from its name
    (see extract_config_number); files for which either cannot be determined are skipped.
    The list of processed files is stored in the output as the TMacro "inputs".
==============================================================================
"""

import sys
import numpy as np
import argparse
import os
import re

from pyradet.h5util import h5reader as h5reader
from pyradet.signal import pulse as ps

'''
# Turn all warnings into errors
# only for debugging
import warnings
warnings.simplefilter("error", RuntimeWarning)

# Trace printing:
# only for debugging
import builtins
import inspect

_original_print = print

def traced_print(*args, **kwargs):
    frame = inspect.currentframe().f_back
    info = inspect.getframeinfo(frame)
    _original_print(f"[{info.filename}:{info.lineno}]", *args, **kwargs)

builtins.print = traced_print
'''

counter = 0


def extract_config_number(filename):
    """
    Returns geometry configuration ID and run ID based on the filename.

    The configuration ID comes from a position keyword in the name (int, bottom, east, west, south,
    north, top -> 0..6). For background runs ("background" in the name), the run ID is the number after
    "run". For calibration runs ("calibration" in the name), 100 is added to the configuration ID and the
    run ID is the mass number of the source isotope (e.g. 137 for "Cs137").

    Returns:
        (configID, runID). configID is an int or None; runID is a str or None.
    """
    filename = filename.split('/')[-1]  # Just the file name
    filename_lower = filename.lower()

    calibration_offset = 100  # Calibration ID offset

    # Geometry configuration mapping
    config_map = {'int': 0, 'bottom': 1, 'east': 2, 'west': 3, 'south': 4, 'north': 5, 'top': 6}

    configID = None
    runID = None

    # Determine configID (even if background or calibration)
    for key, val in config_map.items():
        if key in filename_lower:
            configID = val
            break

    # Background case
    if "background" in filename_lower:
        run_match = re.search(r'run(\d{1,4})', filename_lower)
        if run_match:
            runID = run_match.group(1)
        return configID, runID

    # Calibration case
    elif "calibration" in filename_lower:
        # Match isotope like "Co60", "Cs137"
        isotope_match = re.search(r'[A-Z][a-z]?\d{2,3}', filename)
        if isotope_match:
            mass_number_match = re.search(r'\d{2,3}', isotope_match.group(0))
            if mass_number_match:
                runID = mass_number_match.group(0)
        if configID is not None:
            return int(configID) + calibration_offset, runID
        else:
            print("Could not determine configID from filename:", filename)
            return None, runID

    else:
        print("Unable to identify Config or Run ID from filename:", filename)
        return configID, runID


def main():
    """Parse the arguments, process all input files and write the ROOT output file."""

    from array import array

    ########################
    # parse input arguments
    ########################
    #
    parser = argparse.ArgumentParser(description="Process saberdaq HDF5 files and write to ROOT output")
    parser.add_argument('-f', '--force', action='store_true', help='overwrite existing output file')
    parser.add_argument('-c', '--channels', nargs='+', type=int,
                        default=[0], help='INDICES (not hdwr ID) of channels to be processed')
    parser.add_argument('-i', '--input',  type=str, nargs='*', required=True, help='/path/to/input.hdf5')
    parser.add_argument('-o', '--output', type=str, required=True, help='/path/to/output.root')

    args = parser.parse_args()

    ################################################
    # check to see if ROOT can be imported properly
    ################################################
    #
    try:
        import ROOT
    except ImportError:
        print("Failed to import ROOT module, which is required by this module.")
        exit(-2)

    ############################################################
    # Define parameters needed in the execution of the program.
    ############################################################
    #
    window = 750
    # integration window length in number of samples

    recede = 10
    # number of samples to subtract from pre-trigger-samples in computing baseline

    min_length = 50
    # minimum number of samples for secondary pulse

    overshoot_threshold = 10
    # maximum amount of overshoot a valid event can have

    famr_threshold = 0.75
    # FAMR threshold for identifying pulse as noise

    #########################
    # Create output ROOT file
    #########################
    #
    # Check overwrite options, etc.

    outputname = args.output

    if args.force == True:
        output_file = ROOT.TFile(outputname, "RECREATE")
    else:
        if os.path.exists(outputname):
            print("Output file", outputname, "already exists. Exitting...")
            exit(-3)
        output_file = ROOT.TFile(outputname, "NEW")

    #############################################################
    # Create output ROOT TTree and define output data structures
    #############################################################
    #
    macro = ROOT.TMacro("inputs")
    tree = ROOT.TTree("events", "Tree storing processed quantities from HDF5 raw waveforms")

    n_channels = len(args.channels)

    # The arrays below are the branch buffers: ROOT reads them on every tree.Fill().
    # Per-channel quantities are arrays of length n_channels; element i is channel args.channels[i].

    ###########################################
    # global - common across multiple channels
    #
    configID = array('H', [0])    # geometrical configuration (16 bit, as its branch)
    runID = array('H', [0])    # run ID, in the case of calibration, it is the mass number of source
    eventID = array('I', [0])    # event index
    timestamp = array('L', [0])    # unsigned long from Unix OS
    ttt = array('I', [0])    # time tag from hardware
    ettt = array('I', [0])    # extended time tag from hardware

    ####################################
    # Channel-wise Baseline information
    #
    # Baseline information
    #
    blFlag = array('i', n_channels * [0])
    # bits [1:0]: baseline finder result (ps.BaselineFlag: 0 good, 1/2 only one side found,
    # 3 not found); bit 2: FAMR at or below famr_threshold, bit 3: overshoot below the baseline
    # of overshoot_threshold or more (noise-like); so blFlag < 3 selects good, non-noise events

    # Head
    blLen1 = array('f', n_channels * [0.0])
    blMean1 = array('f', n_channels * [0.0])
    blStd1 = array('f', n_channels * [0.0])
    # only qualifying points

    preTrigMean = array('f', n_channels * [0.0])
    preTrigStd = array('f', n_channels * [0.0])
    # all points

    # Tail
    blLen2 = array('f', n_channels * [0.0])
    blMean2 = array('f', n_channels * [0.0])
    blStd2 = array('f', n_channels * [0.0])
    # only qualifying points

    postTrigMean = array('f', n_channels * [0.0])
    postTrigStd = array('f', n_channels * [0.0])
    # all points

    # Raw waveform information (before baseline subtraction)
    #
    rawFAMR = array('f', n_channels * [0.0])
    # fraction above mid-range
    rawMax = array('i', n_channels * [0])
    rawMaxLoc = array('i', n_channels * [0])
    # value and location of maximum
    rawMin = array('i', n_channels * [0])
    rawMinLoc = array('i', n_channels * [0])

    # Waveform features dependent on baseline subtraction
    #
    blIntercept = array('f', n_channels * [0.0])
    blSlope = array('f', n_channels * [0.0])

    wfmMax = array('f', n_channels * [0.0])
    wfmMaxLoc = array('f', n_channels * [0.0])
    wfmMin = array('f', n_channels * [0.0])
    wfmMinLoc = array('f', n_channels * [0.0])

    wfmIntegral = array('f', n_channels * [0.0])
    wfmAWMT = array('f', n_channels * [0.0])
    # of entire waveform

    # Pulse-level Information
    #
    # Primary Pulse
    #
    ppulseFlag = array('i', n_channels * [0xff])
    # whether pulse starts from and returns to baseline
    ppulseHeight = array('f', n_channels * [0.0])
    ppulseIntegral = array('f', n_channels * [0.0])
    ppulseLen = array('i', n_channels * [0])
    ppulseBeginTime = array('i', n_channels * [0])
    # location of begin of the pulse
    ppulseRiseTime = array('f', n_channels * [0.0])
    ppulsePeakTime = array('i', n_channels * [0])
    ppulseFWHM = array('f', n_channels * [0.0])
    ppulseAWMT = array('f', n_channels * [0.0])

    # Secondary Pulse
    #
    spulseFlag = array('i', n_channels * [0xff])
    spulseHeight = array('f', n_channels * [0.0])
    spulseIntegral = array('f', n_channels * [0.0])
    spulseLen = array('i', n_channels * [0])
    spulseBeginTime = array('i', n_channels * [0])
    spulseRiseTime = array('f', n_channels * [0.0])
    spulsePeakTime = array('i', n_channels * [0])
    spulseFWHM = array('f', n_channels * [0.0])
    spulseAWMT = array('f', n_channels * [0.0])

    # Branches
    # Note: the head/tail baselines are stored as blXxx0/blXxx1 (from the blXxx1/blXxx2 buffers).
    #
    tree.Branch("configID",  configID,  "configID/s")
    tree.Branch("runID",     runID,     "runID/s")
    tree.Branch("eventID",   eventID,   "eventID/i")
    tree.Branch("timestamp", timestamp, "timestamp/l")
    tree.Branch("ttt",       ttt,       "ttt/i")
    tree.Branch("ettt",      ettt,      "ettt/i")

    # Add branches
    tree.Branch("blFlag",  blFlag, f"blFlag[{n_channels}]/I")
    tree.Branch("blLen0",  blLen1, f"blLen0[{n_channels}]/F")
    tree.Branch("blMean0", blMean1, f"blMean0[{n_channels}]/F")
    tree.Branch("blStd0",  blStd1, f"blStd0[{n_channels}]/F")

    tree.Branch("blLen1",  blLen2, f"blLen1[{n_channels}]/F")
    tree.Branch("blMean1", blMean2, f"blMean1[{n_channels}]/F")
    tree.Branch("blStd1",  blStd2, f"blStd1[{n_channels}]/F")

    tree.Branch("preTrigMean", preTrigMean, f"preTrigMean[{n_channels}]/F")
    tree.Branch("preTrigStd",  preTrigStd,  f"preTrigStd[{n_channels}]/F")

    tree.Branch("postTrigMean", postTrigMean, f"postTrigMean[{n_channels}]/F")
    tree.Branch("postTrigStd",  postTrigStd,  f"postTrigStd[{n_channels}]/F")

    tree.Branch("rawFAMR",   rawFAMR,   f"rawFAMR[{n_channels}]/F")
    tree.Branch("rawMax",    rawMax,    f"rawMax[{n_channels}]/I")
    tree.Branch("rawMaxLoc", rawMaxLoc, f"rawMaxLoc[{n_channels}]/I")
    tree.Branch("rawMin",    rawMin,    f"rawMin[{n_channels}]/I")
    tree.Branch("rawMinLoc", rawMinLoc, f"rawMinLoc[{n_channels}]/I")

    tree.Branch("blIntercept", blIntercept, f"blIntercept[{n_channels}]/F")
    tree.Branch("blSlope",     blSlope,     f"blSlope[{n_channels}]/F")

    tree.Branch("wfmMax",    wfmMax,    f"wfmMax[{n_channels}]/F")
    tree.Branch("wfmMaxLoc", wfmMaxLoc, f"wfmMaxLoc[{n_channels}]/F")
    tree.Branch("wfmIntegral", wfmIntegral, f"wfmIntegral[{n_channels}]/F")
    tree.Branch("wfmAWMT",     wfmAWMT,     f"wfmAWMT[{n_channels}]/F")

    tree.Branch("ppFlag",      ppulseFlag,      f"ppFlag[{n_channels}]/I")
    tree.Branch("ppLen",       ppulseLen,       f"ppLen[{n_channels}]/I")
    tree.Branch("ppHeight",    ppulseHeight,    f"ppHeight[{n_channels}]/F")
    tree.Branch("ppIntegral",  ppulseIntegral,  f"ppIntegral[{n_channels}]/F")
    tree.Branch("ppBeginTime", ppulseBeginTime, f"ppBeginTime[{n_channels}]/I")
    tree.Branch("ppRiseTime",  ppulseRiseTime,  f"ppRiseTime[{n_channels}]/F")
    tree.Branch("ppPeakTime",  ppulsePeakTime,  f"ppPeakTime[{n_channels}]/I")
    tree.Branch("ppFWHM",      ppulseFWHM,      f"ppFWHM[{n_channels}]/F")
    tree.Branch("ppAWMT",      ppulseAWMT,      f"ppAWMT[{n_channels}]/F")

    tree.Branch("spFlag",      spulseFlag,      f"spFlag[{n_channels}]/I")
    tree.Branch("spLen",       spulseLen,       f"spLen[{n_channels}]/I")
    tree.Branch("spHeight",    spulseHeight,    f"spHeight[{n_channels}]/F")
    tree.Branch("spIntegral",  spulseIntegral,  f"spIntegral[{n_channels}]/F")
    tree.Branch("spBeginTime", spulseBeginTime, f"spBeginTime[{n_channels}]/I")
    tree.Branch("spRiseTime",  spulseRiseTime,  f"spRiseTime[{n_channels}]/F")
    tree.Branch("spPeakTime",  spulsePeakTime,  f"spPeakTime[{n_channels}]/I")
    tree.Branch("spFWHM",      spulseFWHM,      f"spFWHM[{n_channels}]/F")
    tree.Branch("spAWMT",      spulseAWMT,      f"spAWMT[{n_channels}]/F")

    ######################################################
    # Organize input files in the correct time order.
    #
    file_tuple = []

    for filename in args.input:
        reader = h5reader.DataReader(filename)
        reader.Open()
        timestamp_begin = reader.GetAttributes()['timestamp']
        timestamp_end = reader.GetAttributes()['timestamp_end']
        file_tuple.append((filename, timestamp_begin, timestamp_end))
        reader.Close()

    file_list = [f[0] for f in sorted(file_tuple, key=lambda x: x[1])]

    ######################################################
    # Iterate over the input files.
    #
    for filename in file_list:

        fn = filename

        # Get config and run number based on filename
        a, b = extract_config_number(filename)

        if a is None or b is None:
            print(f"\tConfigID/RunID not identified in {filename}. Skipping...")
            continue

        configID[0] = int(a)
        runID[0] = int(b)
        # extract_config_number may return None, so check None first
        # the return type is str, cast to int

        print(f"\tProcessing {filename} as config {configID[0]} and run {runID[0]}")

        # Create the reader object and get basic settings of the data taking
        #
        reader = h5reader.DataReader(filename)
        reader.Open()

        timestamp_begin = reader.GetAttributes()['timestamp']
        timestamp_end = reader.GetAttributes()['timestamp_end']
        macro.AddLine("{0} {1} {2} {3} {4}".format(filename.split('/')[-1], timestamp_begin, timestamp_end,
                                                   configID[0], runID[0]))

        adc_attr = reader.GetADCAttributes()
        pre_trigger_sample = int(adc_attr['nb_pre_trigger_sample'])
        nb_samples = adc_attr['nb_samples']
        nb_events = adc_attr['nb_events']

        xdata = np.arange(0, nb_samples)
        # x-axis index, used in computing baseline slope

        global counter
        counter = 0
        # used to accumulate event counter as event ID

        ######################
        # Iterate over events
        ######################

        for event_data, event_attr in reader.GetEventIterator():

            eventID[0] = counter
            timestamp[0] = event_attr['timestamp']
            ttt[0] = event_attr['trigger_time_tag']
            ettt[0] = event_attr['option']
            # later may think of a way to combine these two

            ##################################
            # Iterate over different channels
            ##################################

            for i, ch in enumerate(args.channels):

                # Get unprocessed raw waveform and compute some basic quantities.
                #
                raw_wfm = event_data[ch]

                rawFAMR[i] = ps.GetFAMR(raw_wfm)
                rawMax[i] = np.max(raw_wfm)
                rawMin[i] = np.min(raw_wfm)
                rawMaxLoc[i] = np.argmax(raw_wfm)
                rawMinLoc[i] = np.argmin(raw_wfm)

                preTrigMean[i] = np.mean(raw_wfm[:pre_trigger_sample-recede])
                postTrigMean[i] = np.mean(raw_wfm[-(pre_trigger_sample-recede):])
                preTrigStd[i] = np.std(raw_wfm[:pre_trigger_sample-recede])
                postTrigStd[i] = np.std(raw_wfm[-(pre_trigger_sample-recede):])

                # Perform baseline finding
                #
                flag, proc_wfm, mask0, mask1, coeff = ps.BaselineFinder(raw_wfm, pre_trigger_sample)

                # Set flag accordingly
                blFlag[i] = int(flag.value)

                ######################################################################
                # If at least one baseline is found, proceed to perform pulse-finding
                ######################################################################
                #
                if flag != ps.BaselineFlag.NOT_FOUND:

                    # Invert the processed waveform to positive polarity.
                    # Only do this when baseline is reliably found.
                    #
                    proc_wfm *= -1

                    # mask can be obtained in either case
                    #
                    # mask = np.zeros( len(raw_wfm), dtype=bool )

                    mask = mask0+mask1

                    # GOOD: both head and tail baselines found; the baseline is a straight-line fit.
                    # Otherwise only one side was usable and the baseline is a constant.
                    if flag == ps.BaselineFlag.GOOD:

                        baseline = np.polyval(coeff, xdata)

                        blLen1[i] = len(raw_wfm[mask0])
                        blMean1[i] = np.mean(raw_wfm[mask0])
                        blStd1[i] = np.std(raw_wfm[mask0])

                        blLen2[i] = len(raw_wfm[mask1])
                        blMean2[i] = np.mean(raw_wfm[mask1])
                        blStd2[i] = np.std(raw_wfm[mask1])

                        blIntercept[i] = coeff[1]
                        blSlope[i] = coeff[0]

                        wfmMax[i] = np.max(proc_wfm)
                        wfmMaxLoc[i] = np.argmax(proc_wfm)
                        wfmIntegral[i] = np.trapezoid(proc_wfm[pre_trigger_sample-recede:])
                        wfmAWMT[i] = ps.GetAWMT(proc_wfm[pre_trigger_sample-recede:])

                    else:

                        baseline = 0*xdata + coeff[0]

                        blLen1[i] = len(raw_wfm[mask0])  # if mask0 is not None else 0
                        if blLen1[i] > 0:
                            blMean1[i] = np.mean(raw_wfm[mask0])  # if mask0 is not None else 0
                            blStd1[i] = np.std(raw_wfm[mask0])  # if mask0 is not None else 0

                        blLen2[i] = len(raw_wfm[mask1])  # if mask1 is not None else 0
                        if blLen2[i] > 0:
                            blMean2[i] = np.mean(raw_wfm[mask1])  # if mask1 is not None else 0
                            blStd2[i] = np.std(raw_wfm[mask1])  # if mask1 is not None else 0

                        blIntercept[i] = coeff[0]
                        blSlope[i] = 0

                    mean = np.mean(proc_wfm[mask])
                    dev = np.std(proc_wfm[mask])

                    # Even if both baselines have been found, check for noise:
                    # a valid event has little overshoot below the baseline and FAMR above threshold.
                    #
                    if np.min(proc_wfm) > -overshoot_threshold and rawFAMR[i] > famr_threshold:

                        # Find primary pulse, within twice the pre-trigger length of the start.
                        # It is integrated over at least `window` samples.
                        pflag, beg, end = ps.PulseFinder(proc_wfm, threshold=dev, std=dev,
                                                         beg=0, end=2*pre_trigger_sample)
                        ppulseFlag[i] = int(pflag.value)
                        end = max(end, beg+window)

                        if pflag != ps.PulseFlag.NOT_FOUND:
                            end += 1
                            ppulseLen[i] = end - beg
                            ppulseBeginTime[i] = beg
                            ppulseHeight[i] = np.max(proc_wfm[beg:end])
                            ppulseIntegral[i] = np.trapezoid(proc_wfm[beg:end])
                            ppulsePeakTime[i] = np.argmax(proc_wfm[beg:end])+beg
                            # if pflag != ps.PulseFlag.NO_HEAD:
                            #    ppulseRiseTime[i], _, _ = ps.GetRiseTime( proc_wfm[beg:end] )
                            # if pflag == ps.PulseFlag.GOOD:
                            #    ppulseFWHM[i], _, _ = ps.GetFWHM( proc_wfm[beg-recede:end] )
                            # FWHM search has to be moved back a little, otherwise it will end up with an
                            # incomplete pulse. This is because the trigger point may be after 1/2 of the
                            # pulse amplitude. Do this only when the pulse is good.
                            ppulseAWMT[i] = ps.GetAWMT(proc_wfm[beg:end])

                        # Run pulse finding in the auxiliary region (after the primary pulse), with a
                        # higher threshold (5 sigma); keep pulses longer than min_length samples.
                        #
                        if pflag != ps.PulseFlag.NO_TAIL and end < len(proc_wfm)-1:

                            sflag, sbeg, send = ps.PulseFinder(proc_wfm, threshold=5*dev, std=dev,
                                                               beg=end, end=-1)
                            spulseFlag[i] = int(sflag.value)

                            if (sflag != ps.PulseFlag.NOT_FOUND) and send-sbeg > min_length:
                                send += 1
                                spulseLen[i] = send - sbeg
                                spulseBeginTime[i] = sbeg
                                spulseHeight[i] = np.max(proc_wfm[sbeg:send])
                                spulseIntegral[i] = np.trapezoid(proc_wfm[sbeg:send])
                                spulsePeakTime[i] = np.argmax(proc_wfm[sbeg:send])+sbeg
                                # if sflag != ps.PulseFlag.NO_HEAD:
                                #    spulseRiseTime[i], _, _ = ps.GetRiseTime( proc_wfm[sbeg:send] )
                                # if sflag == ps.PulseFlag.GOOD:
                                #    spulseFWHM[i], _, _ = ps.GetFWHM( proc_wfm[sbeg:send] )
                                # compute FWHM only when the pulse is complete
                                spulseAWMT[i] = ps.GetAWMT(proc_wfm[sbeg:send])

                    # At this point, the pulse has failed the noise test: flag each test it failed,
                    # bit 3 for too much overshoot and bit 2 for a FAMR at or below the threshold.
                    # (Earlier versions set the bits of the tests that passed, so an event failing
                    # both got no flag and passed a blFlag < 3 cut.)
                    #
                    else:
                        if np.min(proc_wfm) <= -overshoot_threshold:
                            blFlag[i] += (1 << 3)
                        if rawFAMR[i] <= famr_threshold:
                            blFlag[i] += (1 << 2)

            tree.Fill()

            counter += 1

            # Set branch variables to default values for the next round.
            # blFlag will be set to proper value in each new iteration.

            for i, ch in enumerate(args.channels):

                blLen1[i] = 0
                blMean1[i] = 0
                blStd1[i] = 0

                blLen2[i] = 0
                blMean2[i] = 0
                blStd2[i] = 0

                blIntercept[i] = 0
                blSlope[i] = 0

                wfmMax[i] = 0
                wfmMaxLoc[i] = 0
                wfmMin[i] = 0
                wfmMinLoc[i] = 0

                wfmIntegral[i] = 0
                wfmAWMT[i] = 0

                ppulseFlag[i] = 0xff
                ppulseHeight[i] = 0
                ppulseIntegral[i] = 0
                ppulseLen[i] = 0
                ppulseBeginTime[i] = 0
                ppulseRiseTime[i] = 0
                ppulsePeakTime[i] = 0
                ppulseFWHM[i] = 0
                ppulseAWMT[i] = 0

                spulseFlag[i] = 0xff
                spulseHeight[i] = 0
                spulseIntegral[i] = 0
                spulseLen[i] = 0
                spulseBeginTime[i] = 0
                spulseRiseTime[i] = 0
                spulsePeakTime[i] = 0
                spulseFWHM[i] = 0
                spulseAWMT[i] = 0

        reader.Close()

    macro.Write()
    output_file.Write()
    output_file.Close()


if __name__ == "__main__":
    # try:
    main()
    # except Exception as e:
    #    print( "Exception:", e, "at event", counter)
