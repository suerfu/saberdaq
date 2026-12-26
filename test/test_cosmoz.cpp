// Tests of the Cosmo-Z drivers against the simulated agent and console program in cosmoz/sim.
//
//     test_cosmoz parser|agent|console|serial|config <cszagent-sim> <fake_cosmoz_elf.py>

#include "CosmoZDevice.h"

#include <fcntl.h>
#include <signal.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>

#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>

using std::string;
using std::vector;

#define CHECK( cond ) \
    do{ if( !( cond ) ) throw std::runtime_error( string( "line " )+std::to_string( __LINE__ )+": " #cond ); }while( 0 )

static string agent, console;

static CosmoZParameter Parameters(){
    CosmoZParameter p;
    p.connection = "local";
    p.agent_path = agent;
    p.console_path = console;
    p.pre_trig_sample = 20;
    p.post_trig_sample = 100;
    p.trigger_timeout_ms = 1000;
    for( int ch : { 0, 2 } ){
        p.channel[ch].enable = true;
        p.channel[ch].trigger_type = "fall";
        p.channel[ch].threshold = 8000;
    }
    return p;
}

// Baseline 8192+100*CH before the trigger sample, negative pulse after it.
static void CheckShape( const CosmoZWaveform& w ){
    int row = 0;
    CHECK( w.nsamples==120 );
    for( int ch=0; ch<4; ch++ ){
        if( !( w.chmask>>ch & 1 ) )
            continue;
        const uint16_t* s = &w.samples[row++*w.nsamples];
        int base = 8192+100*( ch+1 );
        CHECK( abs( s[0]-base )<20 && abs( s[19]-base )<20 );
        CHECK( s[20]<base-200 );
    }
    CHECK( w.samples.size()==size_t( row )*w.nsamples );
}

static vector<CosmoZWaveform> AcquireSome( CosmoZDevice& d ){
    vector<CosmoZWaveform> out;
    for( int i=0; i<20 && out.empty(); i++ )
        d.Acquire( out );
    CHECK( !out.empty() );
    return out;
}

static string FakeDir(){
    char name[] = "/tmp/csztestXXXXXX";
    CHECK( mkdtemp( name )!=0 );
    setenv( "CSZ_FAKE_DIR", name, 1 );
    return name;
}

static string ReadFile( const string& path ){
    std::ifstream f( path );
    std::stringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

static void RemoveFakeDir( const string& dir ){
    unlink( ( dir+"/commands.log" ).c_str() );
    rmdir( dir.c_str() );
}


static void TestParser(){

    // the example of the vendor's page
    double mhz = 0;
    int bits = 0;
    CosmoZWaveform w = CosmoZConsoleDevice::ParseCapture( { "capture success.", "#Cosmo-Z RawData Text Format 0.7",
        "#sampling_rate=80.000000", "#chmask=ff", "#resolution=12", "#step chs=8", "------------",
        "     0   2147   2169   2149   2170   2149   2164   2147   2166",
        "     1   2147   2169   2149   2170   2150   2165   2148   2165" }, &mhz, &bits );
    CHECK( w.nsamples==2 && w.chmask==0xff && mhz==80 && bits==12 );
    CHECK( w.samples[1]==2147 && w.samples[2]==2169 && w.samples[15]==2165 );

    CHECK( CosmoZConsoleDevice::ParseCapture( { "timeout" } ).nsamples==0 );

    bool thrown = false;
    try{ CosmoZConsoleDevice::ParseCapture( { "#chmask=3", "0 1" } ); }
    catch( const std::exception& ){ thrown = true; }
    CHECK( thrown );

    // event file: CH3, 48-bit time, 32-bit area, followed by padding
    string f( 448+128, '\0' );
    f[0] = '\xc5'; f[1] = '\x21'; f[448] = '\xc5'; f[449] = '\xc0';
    const uint16_t ev[] = { 0x21, 2, 1, 2, 3, 77, 5, 1, 8192, 9, 0, 0, 100, 16383, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 };
    f.append( reinterpret_cast<const char*>( ev ), sizeof( ev ) );
    vector<CosmoZWaveform> e = CosmoZConsoleDevice::ParseEventFile( f );
    CHECK( e.size()==1 && e[0].chmask==4 && e[0].time48==0x000300020001ull && e[0].height==77 );
    CHECK( e[0].area==0x10005 && e[0].pedestal==8192 && e[0].trigger_length==9 );
    CHECK( e[0].samples==vector<uint16_t>( { 100, 16383 } ) );
}


static void TestAgentModes( CosmoZParameter p ){

    std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
    d->Connect();
    CHECK( d->FPGAVersion()=="23070908" );
    d->Configure();
    vector<CosmoZWaveform> v = AcquireSome( *d );
    CHECK( v.size()==1 && v[0].chmask==5 && v[0].time_valid && !v[0].pulse_info );
    CheckShape( v[0] );
    CHECK( d->Status().find( "ch3=200:" )!=string::npos );
    CHECK( d->TakeWarnings()=="" );

    bool thrown = false;
    try{ d->Console( "rm -rf x" ); }        // only selected /cosmoz.elf functions
    catch( const std::exception& ){ thrown = true; }
    CHECK( thrown );
    CHECK( d->Console( "xadc" ).find( "vccint" )!=string::npos );    // still usable after an error
}


static void TestAgent(){

    string dir = FakeDir();
    CosmoZParameter p = Parameters();
    TestAgentModes( p );

    // the same through TCP, twice, as the agent serves one client after the other
    int port = 20000+getpid()%20000;
    pid_t pid = fork();
    if( pid==0 ){
        execl( agent.c_str(), agent.c_str(), "--bind", "127.0.0.1", "--port", std::to_string( port ).c_str(),
               "--console", console.c_str(), (char*)0 );
        _exit( 127 );
    }
    usleep( 300000 );
    try{
        p.connection = "tcp";
        p.host = "127.0.0.1";
        p.port = port;
        TestAgentModes( p );
        TestAgentModes( p );
        kill( pid, SIGTERM );
    }
    catch( ... ){
        kill( pid, SIGTERM );
        throw;
    }
    waitpid( pid, 0, 0 );
    p.connection = "local";

    // sequence of waveforms
    p.sequence = 5;
    {
        std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
        d->Connect();
        d->Configure();
        vector<CosmoZWaveform> v = AcquireSome( *d );
        CHECK( v.size()==5 && v[0].time_valid && !v[1].time_valid );
        CheckShape( v[4] );
    }

    // event mode with pulse data
    p.sequence = 1;
    p.mode = CosmoZParameter::EVENT;
    p.channel[2].trigger_type = "linkage";
    {
        std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
        d->Connect();
        d->Configure();
        vector<CosmoZWaveform> v = AcquireSome( *d );
        CHECK( v.size()>20 && v[0].chmask==1 && v[1].chmask==4 && v[0].time48==v[1].time48 );
        CHECK( v[1].pulse_info && v[1].pedestal==8492 );
        CheckShape( v[1] );
    }

    // no trigger enabled: timeout, not an error. Excessive pre-trigger: error.
    p.mode = CosmoZParameter::SCOPE;
    p.trigger_timeout_ms = 50;
    p.channel[0].trigger_type = p.channel[2].trigger_type = "off";
    {
        std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
        d->Connect();
        d->Configure();
        vector<CosmoZWaveform> v;
        CHECK( !d->Acquire( v ) && v.empty() );
    }
    p.pre_trig_sample = 1000;
    bool thrown = false;
    try{
        std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
        d->Connect();
        d->Configure();
    }
    catch( const std::exception& e ){
        thrown = string( e.what() ).find( "exceeds the maximum of 255" )!=string::npos;
    }
    CHECK( thrown );
    RemoveFakeDir( dir );
}


static void ConsoleModes( CosmoZParameter p, const string& dir ){

    p.driver = "console";
    p.data_dir = dir;
    p.sequence = 2;
    p.dac[0].enable = true;
    p.dac[0].ampl = 0.1;
    p.ext_trigger[1] = "rise";
    {
        std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
        d->Connect();
        CHECK( d->FPGAVersion()=="23070908" );
        d->Configure();
        vector<CosmoZWaveform> v = AcquireSome( *d );
        CHECK( v.size()==2 && v[1].chmask==5 && !v[1].time_valid );
        CheckShape( v[0] );
        CheckShape( v[1] );
        CHECK( d->TakeWarnings()=="" );
        d->StopDAC();
    }
    string log = ReadFile( dir+"/commands.log" );
    for( const char* expected : { "adc freq 125\n", "trig 1 fall 8000 local\n", "trig 2 off ", "trig ext2 rise\n",
                                  "trig or\n", "pretrig pre=20\n", "pretrig post=100\n", "dac 1 func sin freq 1000.0",
                                  "capture 120 ch=0x5 trig=normal timeout=1000 maxseq=2\n", "dac 1 off\n" } )
        if( log.find( expected )==string::npos )
            throw std::runtime_error( string( "command not sent: " )+expected+"\n"+log );

    p.mode = CosmoZParameter::EVENT;
    p.sequence = 1;
    std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
    d->Connect();
    d->Configure();
    vector<CosmoZWaveform> v = AcquireSome( *d );
    CHECK( v.size()==40 && v[1].chmask==4 && v[1].time48==( 1ull<<32 ) && v[1].area==70000 );
    CheckShape( v[39] );
    CHECK( access( ( dir+"/saberdaq_events.tmp" ).c_str(), F_OK )!=0 );
}


static void TestConsole(){

    string dir = FakeDir();
    CosmoZParameter p = Parameters();
    ConsoleModes( p, dir );

    setenv( "CSZ_FAKE_NO_TRIGGER", "1", 1 );
    p.driver = "console";
    p.trigger_timeout_ms = 200;
    std::unique_ptr<CosmoZDevice> d = CosmoZDevice::Create( p );
    d->Connect();
    vector<CosmoZWaveform> v;
    for( int i=0; i<6; i++ )
        CHECK( !d->Acquire( v ) );
    CHECK( v.empty() );
    unsetenv( "CSZ_FAKE_NO_TRIGGER" );

    p.console_path = "/nonexistent";
    d = CosmoZDevice::Create( p );
    bool thrown = false;
    try{ d->Connect(); }
    catch( const std::exception& ){ thrown = true; }
    CHECK( thrown );
    RemoveFakeDir( dir );
}


// A pseudo terminal with an interactive shell (echo and prompts) plays the board's USB-UART.
static pid_t SerialBoard( int& master, string& device ){
    master = posix_openpt( O_RDWR | O_NOCTTY );
    CHECK( master>=0 && grantpt( master )==0 && unlockpt( master )==0 );
    device = ptsname( master );
    return 0;
}

static void WithSerialBoard( void (*test)( CosmoZParameter, const string& ), const string& dir ){
    // two pseudo terminals joined by a relay process: computer <-> board
    int m1, m2;
    string computer, board;
    SerialBoard( m1, computer );
    SerialBoard( m2, board );
    int hold1 = open( computer.c_str(), O_RDWR | O_NOCTTY );   // keeps the terminals alive
    int hold2 = open( board.c_str(), O_RDWR | O_NOCTTY );
    termios raw;
    tcgetattr( hold1, &raw );
    cfmakeraw( &raw );
    tcsetattr( hold1, TCSANOW, &raw );

    pid_t shell = fork();
    if( shell==0 ){
        setsid();
        int t = open( board.c_str(), O_RDWR );     // becomes the controlling terminal
        dup2( t, 0 ); dup2( t, 1 ); dup2( t, 2 );
        for( int fd=3; fd<64; fd++ )
            close( fd );
        setenv( "PS1", "root@cszmini:~# ", 1 );
        execl( "/bin/sh", "sh", "-i", (char*)0 );
        _exit( 127 );
    }
    pid_t relay[2];
    for( int i=0; i<2; i++ ){
        relay[i] = fork();
        if( relay[i]==0 ){
            int from = i==0 ? m1 : m2, to = i==0 ? m2 : m1;
            char buf[512];
            ssize_t n;
            while( ( n = read( from, buf, sizeof( buf ) ) )>0 )
                for( ssize_t k=0, w; k<n; k+=w )
                    if( ( w = write( to, buf+k, n-k ) )<=0 )
                        _exit( 1 );
            _exit( 0 );
        }
    }
    string error;
    try{
        CosmoZParameter p = Parameters();
        p.connection = "serial";
        p.serial_device = computer;
        test( p, dir );
    }
    catch( const std::exception& e ){ error = e.what(); }
    for( pid_t pid : { relay[0], relay[1], shell } ){
        kill( pid, SIGKILL );
        waitpid( pid, 0, 0 );
    }
    for( int fd : { m1, m2, hold1, hold2 } )
        close( fd );
    if( !error.empty() )
        throw std::runtime_error( "serial: "+error );
}

static void TestSerial(){
    string dir = FakeDir();
    WithSerialBoard( ConsoleModes, dir );
    WithSerialBoard( []( CosmoZParameter p, const string& ){ TestAgentModes( p ); }, dir );
    RemoveFakeDir( dir );
}


static string Parse( std::initializer_list< std::pair<const char*, const char*> > settings, CosmoZParameter& p ){
    ConfigParser cfg;
    for( auto& s : settings )
        cfg.AddParameter( string( "/module/daq/board0/" )+s.first, s.second );
    p = CosmoZParameter();
    return p.SetParamFromConfig( &cfg, "/module/daq/board0/" );
}

static void TestConfig(){
    CosmoZParameter p;
    string e = Parse( { { "channel*/enable", "true" }, { "channel*/trigger_type", "fall" }, { "channel0/threshold_volt", "-0.1" },
                        { "channel3/enable", "false" }, { "channel1/trigger_type", "discri" }, { "channel1/threshold", "150" },
                        { "pre_trigger_window_us", "1" }, { "post_trigger_window_us", "2" } }, p );
    if( e!="" )
        throw std::runtime_error( e );
    CHECK( p.GetChannelMask()==7 && p.channel[0].threshold==6554 && p.channel[1].threshold==150 );
    CHECK( p.pre_trig_sample==125 && p.GetSamples()%2==0 && p.GetSamples()>=375 && !p.trig_over_threshold );
    CHECK( p.GetTotalSizeInByte()==16+2*3*p.GetSamples() );

    // rejected settings
    CHECK( Parse( { { "channel0/trigger_type", "fall" } }, p )!="" );                                       // no channel
    CHECK( Parse( { { "channel0/enable", "true" } }, p )!="" );                                             // no trigger
    CHECK( Parse( { { "channel0/enable", "true" }, { "trigger", "auto" } }, p )=="" );
    CHECK( Parse( { { "channel0/enable", "true" }, { "trigger", "auto" }, { "sampling_rate_mhz", "250" } }, p )!="" );
    CHECK( Parse( { { "channel0/enable", "true" }, { "trigger", "auto" }, { "driver", "console" } }, p )!="" );   // tcp
    CHECK( Parse( { { "channel0/enable", "true" }, { "trigger", "auto" }, { "dac1/amplitude_v", "0.6" } }, p )!="" );
    CHECK( Parse( { { "channel0/enable", "true" }, { "trigger", "auto" }, { "setup_commands", "xadc; reboot" } }, p )!="" );
}


int main( int argc, char** argv ){
    if( argc!=4 ){
        std::cerr << "usage: test_cosmoz parser|agent|console|serial|config <cszagent-sim> <fake_cosmoz_elf.py>\n";
        return 2;
    }
    string what = argv[1];
    agent = argv[2];
    console = argv[3];
    try{
        if( what=="parser" ) TestParser();
        else if( what=="agent" ) TestAgent();
        else if( what=="console" ) TestConsole();
        else if( what=="serial" ) TestSerial();
        else if( what=="config" ) TestConfig();
        else return 2;
    }
    catch( const std::exception& e ){
        std::cerr << what << " FAILED: " << e.what() << std::endl;
        return 1;
    }
    std::cout << what << " passed\n";
    return 0;
}
