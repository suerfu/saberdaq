#ifndef COSMOZPARAMETER_H
    #define COSMOZPARAMETER_H 1

#include <cstdint>
#include <string>
#include <vector>

#include "ConfigParser.h"
#include "H5FileManager.h"


/// Settings of one ADC channel of a Cosmo-Z Mini.
struct CosmoZChannelParameter {
    bool enable = false;
    std::string label;
    std::string trigger_type = "off";
        //!< off, upper, lower, rise, fall, cross, discri or linkage (see cfg/cosmoz_mini.toml).
    int threshold = 8192;
        //!< ADC counts; for discri the distance from the pedestal.
    bool global_event = false;
        //!< Event mode: record on the global trigger instead of the channel's own trigger.

    bool AbsoluteThreshold() const {
        return trigger_type!="off" && trigger_type!="linkage" && trigger_type!="discri";
    }
};


/// Settings of one DAC output (function generator).
struct CosmoZDACParameter {
    bool enable = false;
    std::string func = "sin";   //!< sin, squ, ramp, saw, pulse, dc, noise
    double freq = 1000;         //!< Hz
    double ampl = 0;            //!< V; the output swings from offset-ampl to offset+ampl
    double offset = 0;          //!< V
    double duty = 50;           //!< %, for pulse
    double load = 50;           //!< Ohm; 0: high impedance
};


/// Parameters of a Cosmo-Z Mini (4 channels, 14 bit, 125 MS/s; https://www.cosmoz.jp/cszmini.html).
class CosmoZParameter {

public:

    static const int NCHANNEL = 4;
    static const int NEXTTRIG = 4;
    static const int NDAC = 2;
    static const int ADC_BITS = 14;
    static constexpr double TIME_UNIT_HZ = 100e6;   //!< time stamps count 10 ns

    enum Mode {
        SCOPE,  //!< all channels simultaneously on the global trigger
        EVENT   //!< each channel on its own trigger, with pulse height and area from the FPGA
    };

    std::string SetParamFromConfig( ConfigParser* p, const std::string& dir );
        //!< Reads the board table `dir` ("/module/daq/board0/"). Returns an error message, or "".

    // connection
    std::string driver = "agent";       //!< agent (cszagent on the board) or console (/cosmoz.elf)
    std::string connection = "tcp";     //!< tcp, ssh, serial or local
    std::string host = "cszmini";
    int port = 0;                       //!< TCP port; 0: default of the agent
    std::string ssh_user = "root";
    std::string ssh_key;
    int ssh_port = 22;
    std::string serial_device = "/dev/ttyUSB0";
    int serial_baud = 115200;
    std::string agent_path = "/home/share/cszagent";
    std::string console_path = "/cosmoz.elf";
    std::string data_dir = "/home/share/data";

    // acquisition
    Mode mode = SCOPE;
    int sampling_mhz = 125;
    uint32_t pre_trig_sample = 0;
    uint32_t post_trig_sample = 0;
    int sequence = 1;                   //!< scope mode: waveforms per transfer
    int trigger_timeout_ms = 500;       //!< scope mode: longest wait for a trigger before re-arming
    int event_batch_s = 1;              //!< event mode: seconds of data per transfer
    double coincidence_ns = 100;        //!< event mode: channels within this time form one event
    bool auto_trigger = false;          //!< scope mode: do not wait for a trigger
    int auto_period_ms = 1000;
    int monitor_interval_s = 60;        //!< log temperature and trigger rates; 0: never

    // trigger
    bool trigger_or = true;
    std::string ext_trigger[NEXTTRIG] = { "off", "off", "off", "off" };
    bool trig_over_threshold = false;   //!< pulse polarity for the analysis; from the trigger types

    CosmoZChannelParameter channel[NCHANNEL];
    CosmoZDACParameter dac[NDAC];
    std::vector<std::string> setup_commands;    //!< extra /cosmoz.elf commands sent at configuration

    // read back from the board
    std::string fpga_version;

    uint32_t GetChannelMask() const;
    unsigned int GetNChannelEnabled() const;
    unsigned int GetSamples() const { return pre_trig_sample+post_trig_sample; }
        //!< Samples per channel; always even, since SaberBoardRawData packs two in a word.
    unsigned int GetTotalSizeInByte() const { return 16+2*GetNChannelEnabled()*GetSamples(); }

    void ExportHDF5( H5FileManager* h5man, unsigned int board_index ) const;
};

#endif
