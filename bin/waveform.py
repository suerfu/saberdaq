#!/bin/env python3
"""Display waveforms recorded by saberdaq in HDF5 files.

Modes:
  * -i FILE ...: print the file, group and selected event (--event) attributes, then exit.
  * default: plot the selected events (--event) and channels (--channel) of each file (-f), optionally
    baseline-subtracted (-b), as their FFT (--fft), and with threshold/trigger markers (-a).
  * -s/--sum: plot the average baseline-subtracted pulse shape (or average FFT amplitude) of the
    first --event[0] events (all events if 0) of channel --channel[0].

Unless -o "" is given, the plotted data are also written as CSV files in the current directory
(name derived from the input file unless -o NAME is given).

Usage: waveform.py -f FILE [FILE ...] [-e EVENT ...] [-c CH ...] [-b] [-s] [-a] [--fft] [-o NAME]
       waveform.py -i FILE [FILE ...] [-e EVENT ...] [-v]

A sample period of 4 ns is assumed throughout.
"""

import sys
import argparse
import copy

import h5py as h5
import numpy as np
import matplotlib
import matplotlib.pyplot as plt

# Some global settings for plotting
fontsize = 12
textsize = 10
linewidth = 1.5
labelsize = 10

# default figure size, golden ratio!
figsize = (5.2, 5.2/1.618)
figdpi = 300
gridwidth = 0.3

# matplotlib.rcParams['font.family'] = ['Times New Roman']
matplotlib.rcParams['mathtext.fontset'] = 'stix'
matplotlib.rcParams['mathtext.default'] = 'rm'

original_cmap = plt.cm.jet
cmap = copy.copy(original_cmap)
cmap.set_bad(color='white')

colors = plt.rcParams['axes.prop_cycle'].by_key()['color']


##################################################
# function to displays file attributes iteratively
##################################################

def display_attributes(filename, eventList, print_config=False):
    """Print the attributes of an HDF5 file, of its groups and of the selected events.

    Args:
        filename: path to the HDF5 file.
        eventList: indices of the events whose attributes are printed (in groups containing events).
        print_config: also print the (long) 'config' attribute holding the configuration file.
    """

    file = h5.File(filename, 'r')

    print()

    # Iterate over file's global attributes.
    #
    for key in file.attrs.keys():

        # The configuration file is long, so only print it upon request.
        #
        if key == 'config':

            if print_config:
                print('/'+key, ' : ', file.attrs[key])
            else:
                print('configuration file skipped. Use -v option to display configuration file')
                continue

        else:
            print('/'+key, ' : \t\t', file.attrs[key],)

    print()

    for group in file.keys():

        print('\tGroup', group, 'attributes:')

        for key in file[group].attrs.keys():
            print('\t/'+group+'/'+key, ':\t\t', file[group].attrs[key])

        print()
        print('\tGroup', group, 'members:')

        # For long event lists, only print the selected ones.
        if 'nb_events' in file[group].attrs.keys() and file[group].attrs['nb_events'] > 0:

            print()

            for evtID in eventList:

                if file[group].attrs['nb_events'] > evtID:
                    eventName = group+'/event_{}'.format(evtID)

                    for key_event in file[eventName].attrs.keys():
                        print('\t\t/'+eventName+'/'+key_event, ':', file[eventName].attrs[key_event])
                else:
                    print(evtID, 'exceeded maximum number of events (', file[group].attrs['nb_events'], ')')

        # This group does not contain events, print everything.
        else:

            for key in file[group].keys():
                print('\t/'+group+'/'+key, ':\t\t', file[group][key])

                for key2 in file[group][key].attrs.keys():
                    print('\t\t'+group+'/'+key+'/'+key2, ':', file[group][key].attrs[key2])

        print()

    file.close()


#########################################
# function to retrieve waveform from file
#########################################

def get_waveform(filename, index=0, channel=0):
    """Return the waveform of one channel of one event as a numpy array.

    Args:
        filename: path to an HDF5 file, or an already open h5py.File.
        index: event index.
        channel: channel index within the event (not the hardware channel ID).

    Raises:
        Exception: if the event or channel index is out of range.
    """

    data = None
    file = None

    if isinstance(filename, str):
        file = h5.File(filename, 'r')
    else:
        file = filename

    max_evt = file['/adc_0/'].attrs['nb_events']

    if index >= max_evt:
        if isinstance(filename, str):
            file.close()        # only a file opened here
        raise Exception('Trying to access event index {} beyond number of events {}'.format(index, max_evt))

    event = 'event_{}'.format(index)
    data = np.array(file['adc_0'][event])

    if channel >= len(data):      # data is [channel, sample]
        if isinstance(filename, str):
            file.close()
        raise Exception('Trying to access channel index {} beyond number of enabled channels {}'.format(
            channel, len(data)))

    if isinstance(filename, str):
        file.close()

    return np.array(data[channel, :])


#############################################################
# function to estimate baseline by summing pre trigger window
#############################################################

def baseline(data, pre_trig_window):
    """Return the mean and standard deviation of the pre-trigger samples (excluding the last 5)."""
    arr = data[0:pre_trig_window-5]
    return np.average(arr), np.std(arr)


##########################
# main program
##########################

def main():
    """Parse the arguments and print file information or plot the waveforms/average/FFT."""

    # Parse arguments for configuration.
    # Key parameters are:
    #   files to be opened and read
    #   channels to be read and plotted
    #   event indexes to be displayed in the final plot; plotting multiple events is allowed

    parser = argparse.ArgumentParser(prog='waveform',
                                     description='Displays saberdaq waveform recorded in the HDF5 file',
                                     epilog='')

    parser.add_argument('-i', '--info',
                        metavar='info',
                        nargs='*',
                        help='Displays information about the HDF5 files. No other actions will be taken.')

    parser.add_argument('-v', '--verbose',
                        action='store_true',
                        help='Verbosity: displays configuration file as well in info mode.')

    parser.add_argument('-f', '--file',
                        metavar='filename(s)',
                        nargs='*',
                        help='HDF5 files to read and display event(s).')

    parser.add_argument('-o', '--output',
                        metavar='output',
                        default='auto',
                        nargs='?',
                        help='Write the output to text file as ASCII.')

    parser.add_argument('--no-output',
                        action='store_true',
                        help='Disable output to ASCII text file.')

    parser.add_argument('-b', '--baseline',
                        action='store_true',
                        help='Subtracts baseline. Baseline estimated as average of waveform in the '
                             'pre-trigger window.')

    parser.add_argument('-s', '--sum',
                        action='store_true',
                        help='Computes average pulse shape by averaging all waveforms in the file or '
                             'specified via --event.')

    parser.add_argument('-a', '--aux',
                        action='store_true',
                        help='Draw auxilliary information on the plot such as trigger threshold')

    parser.add_argument('--fft',
                        action='store_true',
                        help='Computes FFT of the waveform. In this mode, --event is used to specify '
                             'number of events to average.')

    parser.add_argument('-c', '--channel',
                        metavar='Channel ID',
                        nargs='*',
                        type=int,
                        default=[0],
                        help='Index of channel(s) to be displayed. Default is 0 only.')

    parser.add_argument('-e', '--event',
                        metavar='event ID',
                        nargs='*',
                        type=int,
                        default=[0],
                        help='ID of event(s) to be displayed. In sum/average mode, this is the number '
                             'of events to sum.')

    args = parser.parse_args()

    ###########################################################################
    # If info option is given, then display the attributes of the file and exit.
    ###########################################################################

    if args.info != None:

        # Iterate through each file.
        for file in args.info:
            display_attributes(file, args.event, args.verbose)

        exit(0)

    ######################
    # Preparing the figure
    ######################

    fig, ax = plt.subplots(figsize=(10, 6))

    #####################################
    # Process the list of files specified
    #####################################

    pre_trig_window = 0
    threshold_cur = 0
    threshold_plotted_list = []

    for file in args.file:

        print('Processing', file)

        with h5.File(file, 'r') as f:
            if 'nb_pre_trigger_sample' in f['adc_0'].attrs.keys():
                pre_trig_window = f['adc_0'].attrs['nb_pre_trigger_sample']
            else:
                pre_trig_window = f['adc_0'].attrs['pre_trigger_sample']
            threshold = f['adc_0'].attrs['channel_threshold']

        minimum, maximum = 4096, 0

        #########################################################
        # If not in average mode, plot individual selected pulses
        #########################################################

        if args.sum == False:

            for event in args.event:

                # For each event, plot traces for all channels specified.

                for chan in args.channel:

                    if isinstance(chan, int):
                        threshold_cur = threshold
                    else:
                        threshold_cur = threshold[chan]

                    data = get_waveform(file, event, chan)

                    ###################################################
                    # If argument is specified, subtract baseline first
                    ###################################################

                    if args.baseline == True:
                        avg, _ = baseline(data, pre_trig_window)
                        data = (avg - data)

                    #################
                    # Making the plot
                    #################

                    data_x = None

                    # If fft option is not specified, plot the waveform directly (time in us).
                    #
                    if args.fft == False:

                        data_x = 0.004 * np.arange(0, len(data), 1) if args.fft == False else freq
                        data_plt = data

                        plt.plot(data_x, data_plt,
                                 label=file.split('/')[-1]+', channel {} event {}'.format(chan, event))

                        # In the final plot, threshold will be marked, so now append the threshold onto the
                        # list (should be a unique set).
                        #
                        if threshold_cur not in threshold_plotted_list and args.baseline == False:
                            threshold_plotted_list.append(threshold_cur)

                    # If fft option is specified, first take the Fourier transform and then plot the
                    # amplitude of the transform.
                    #
                    else:
                        data_plt = np.fft.rfft(data)
                        data_x = np.fft.rfftfreq(len(data), 0.004)
                        data_plt /= np.abs(data_plt[1] - data_plt[0]) * len(data)

                        plt.plot(data_x, data_plt,
                                 label=file.split('/')[-1]+', channel {} event {}'.format(chan, event))

                    # Write the processed information to file if specified
                    #
                    if args.output != "":

                        # Get the output name; if auto, derive it from the input file name.
                        output_name = (file.split('/')[-1].removesuffix(".hdf5") if args.output == "auto"
                                       else args.output)

                        rows = ['{}, {}'.format(i, j) for i, j in zip(data_x, data_plt)]
                        text = '\n'.join(rows)
                        text += '\n'

                        with open(output_name + "_e{}.csv".format(event), 'w') as output_file:
                            output_file.write(text)

                    minimum = min(np.min(data), minimum)
                    maximum = max(np.max(data), maximum)

            # If fft option is not enabled, plot the trigger points of each trace and the portion of
            # pre-trigger window. This is only true for waveform mode, not fft.
            #
            if args.fft == False and args.aux == True:

                for tc in threshold_plotted_list:
                    plt.plot(0.004 * np.arange(0, len(data), 1), tc * np.ones(len(data)),
                             ':', label='threshold ({})'.format(file.split('/')[-1]))

                delta = maximum - minimum
                plt.plot(0.004 * pre_trig_window * np.ones(2), [minimum - .1*delta, maximum + 0.1*delta], ':',
                         label='trigger ({})'.format(file.split('/')[-1]))

        else:

            nb_events = 0
            # number of events to read
            Sum = 0
            # the actual sum.

            with h5.File(file, 'r') as f:

                print('Processing', f)

                nb_events = f['adc_0'].attrs['nb_events']
                nSum = args.event[0]

                # --event argument will be number of events to sum if in --average/--sum mode
                # if it is not specified, then all events will be processed.
                if nSum == 0:
                    nSum = nb_events

                nSum = min(nb_events, nSum)

                # Iterate over the required number of events and compute Sum.
                #
                for event in range(0, nSum):

                    if event % 100 == 0:
                        print('Processing event {}'.format(event), end='\r')

                    data = get_waveform(file, event, args.channel[0])
                    # channel should be added here!

                    # In the sum mode always subtract baseline (and invert the pulse).
                    avg, _ = baseline(data, pre_trig_window)

                    # If fft is not required, directly average the waveform.
                    #
                    if args.fft == False:
                        Sum += (avg - data)

                    # If sum and fft are enabled simultaneously, one must compute fft first and then sum
                    # and average.
                    else:
                        data = avg - data
                        data_fft = np.fft.rfft(data)
                        freq = np.fft.rfftfreq(len(data), 0.004)
                        data_fft /= (freq[1] - freq[0]) * len(data)
                        Sum += np.abs(data_fft)

                print()

            data_x = None

            if args.fft == False:
                Sum /= np.max(Sum)
                # normalize such that highest sample is 1.
                data_x = 0.004 * np.arange(0, len(Sum), 1)
            else:
                Sum /= nSum
                # normalize by averaging
                data_x = np.fft.rfftfreq(len(data), 0.004)

            plt.plot(data_x, Sum, label=file.split('/')[-1])

            if args.output != "":

                output_name = (file.split('/')[-1].removesuffix(".hdf5") if args.output == "auto"
                               else args.output)

                rows = ['{}, {}'.format(i, j) for i, j in zip(data_x, Sum)]
                text = '\n'.join(rows)
                text += '\n'

                with open(output_name + "_sum{}.csv".format(nSum), 'w') as output_file:
                    output_file.write(text)

    if args.fft == False:

        plt.xlabel('Time [us]')
        plt.ylabel('ADC Count [a.u.]')

        if args.sum == True:
            plt.yscale('log')

    else:
        plt.xlabel('Frequency [MHz]')
        plt.ylabel('Power [a.u.]')
        plt.yscale('log')

    plt.legend()
    plt.show()


if __name__ == "__main__":
    main()
