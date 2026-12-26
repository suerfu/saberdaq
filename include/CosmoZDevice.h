#ifndef COSMOZDEVICE_H
    #define COSMOZDEVICE_H 1

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "CosmoZLink.h"
#include "CosmoZParameter.h"


/// Waveforms as delivered by the board: all channels in scope mode, one channel in event mode.
struct CosmoZWaveform {
    uint32_t chmask = 0;        //!< bit 0 = CH1
    uint32_t nsamples = 0;      //!< per channel
    uint64_t time48 = 0;        //!< 10 ns units since the FPGA was started
    bool time_valid = false;
    bool pulse_info = false;    //!< the following four are valid
    uint32_t height = 0;
    uint32_t area = 0;
    uint32_t pedestal = 0;
    uint32_t trigger_length = 0;
    std::vector<uint16_t> samples;      //!< [channel][sample]
};


/// Access to a Cosmo-Z Mini. All methods throw std::runtime_error on failure.
class CosmoZDevice {

public:

    static std::unique_ptr<CosmoZDevice> Create( const CosmoZParameter& param );

    virtual ~CosmoZDevice(){}

    virtual void Connect() = 0;

    void Configure();
        //!< Writes all settings to the board. Starts nothing.

    virtual bool Acquire( std::vector<CosmoZWaveform>& out ) = 0;
        //!< Arms the board once and appends what it recorded. Returns false if no trigger came
        //!< within the timeout. Blocks for at most about the timeout plus the transfer time.

    virtual std::string Console( const std::string& args ) = 0;
        //!< Runs "/cosmoz.elf <args>" on the board and returns its output.

    virtual std::string FPGAVersion() = 0;

    virtual std::string Status() = 0;
        //!< One line with temperature and trigger rates.

    void StopDAC();

    std::string TakeWarnings();
        //!< Returns and clears messages about unexpected answers of the board.

protected:

    explicit CosmoZDevice( const CosmoZParameter& p ) : param( p ){}

    virtual void ConfigureADC() = 0;
    virtual void ConfigureTrigger() = 0;

    void CheckBatch( double sampling_mhz, int resolution );
        //!< Compares what the board reports with the configuration. 0: not reported.

    std::unique_ptr<CosmoZLink> OpenLink( const std::string& remote_command );
        //!< Opens ssh/local/serial with a shell; for ssh and local running remote_command.

    void Warn( const std::string& s );

    CosmoZParameter param;

private:

    std::string warnings;
    std::vector<std::string> warned;
};


/// Uses the program cosmoz/cszagent.cpp running on the board.
class CosmoZAgentDevice : public CosmoZDevice {

public:

    explicit CosmoZAgentDevice( const CosmoZParameter& p ) : CosmoZDevice( p ){}
    ~CosmoZAgentDevice();

    void Connect() override;
    bool Acquire( std::vector<CosmoZWaveform>& out ) override;
    std::string Console( const std::string& args ) override;
    std::string FPGAVersion() override;
    std::string Status() override;

protected:

    void ConfigureADC() override;
    void ConfigureTrigger() override;

private:

    std::string Command( const std::string& cmd, std::vector<CosmoZWaveform>* events=0, int timeout_ms=5000 );
    std::string ReadReply( std::vector<CosmoZWaveform>* events, int timeout_ms );

    std::unique_ptr<CosmoZLink> link;
};


/// Uses only the vendor's console program /cosmoz.elf through a shell on the board: nothing needs
/// to be installed, but every acquisition starts a program and transfers text, so it is slow.
class CosmoZConsoleDevice : public CosmoZDevice {

public:

    explicit CosmoZConsoleDevice( const CosmoZParameter& p ) : CosmoZDevice( p ){}

    void Connect() override;
    bool Acquire( std::vector<CosmoZWaveform>& out ) override;
    std::string Console( const std::string& args ) override;
    std::string FPGAVersion() override;
    std::string Status() override;

    static CosmoZWaveform ParseCapture( const std::vector<std::string>& lines, double* sampling_mhz=0, int* resolution=0 );
        //!< Decodes the text printed by "/cosmoz.elf capture". No rows: nsamples = 0.

    static std::vector<CosmoZWaveform> ParseEventFile( const std::string& bytes );
        //!< Decodes an event file ("low-rate pulse data", magic 0x21c5) of the board, see
        //!< https://www.cosmoz.jp/tutorial/fileformat.html

protected:

    void ConfigureADC() override;
    void ConfigureTrigger() override;

private:

    std::vector<std::string> Shell( const std::string& cmd, int timeout_ms=10000, int* status=0 );

    std::unique_ptr<CosmoZLink> link;
    int failures = 0;
};

#endif
