#include "CosmoZDevice.h"
#include "CosmoZProtocol.h"

#include <algorithm>
#include <chrono>
#include <cstring>
#include <sstream>
#include <stdexcept>

using std::string;
using std::vector;

namespace {

string Trim( const string& s ){
    size_t a = s.find_first_not_of( " \t\r\n" );
    return a==string::npos ? "" : s.substr( a, s.find_last_not_of( " \t\r\n" )-a+1 );
}

// Value of "key=value" in a list separated by blanks, or "".
string Value( const string& text, const string& key ){
    std::istringstream is( text );
    string word;
    while( is >> word )
        if( word.compare( 0, key.size()+1, key+"=" )==0 )
            return word.substr( key.size()+1 );
    return "";
}

string Hex( uint32_t v ){
    std::ostringstream os;
    os << "0x" << std::hex << v;
    return os.str();
}

unsigned int CountBits( uint32_t v ){
    unsigned int n = 0;
    for( ; v!=0; v &= v-1 )
        ++n;
    return n;
}

}


//======= common ===============================================================================

std::unique_ptr<CosmoZDevice> CosmoZDevice::Create( const CosmoZParameter& p ){
    if( p.driver=="console" )
        return std::unique_ptr<CosmoZDevice>( new CosmoZConsoleDevice( p ) );
    return std::unique_ptr<CosmoZDevice>( new CosmoZAgentDevice( p ) );
}


std::unique_ptr<CosmoZLink> CosmoZDevice::OpenLink( const string& cmd ){
    if( param.connection=="serial" )
        return CosmoZLink::OpenSerial( param.serial_device, param.serial_baud );
    if( param.connection=="local" )
        return CosmoZLink::OpenProcess( { "/bin/sh", "-c", cmd } );
    // BatchMode: fail instead of asking for a password that nobody can type
    vector<string> argv = { "ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                            "-o", "ServerAliveInterval=5", "-p", std::to_string( param.ssh_port ) };
    if( !param.ssh_key.empty() )
        argv.insert( argv.end(), { "-i", param.ssh_key } );
    argv.insert( argv.end(), { param.ssh_user+"@"+param.host, cmd } );
    return CosmoZLink::OpenProcess( argv );
}


void CosmoZDevice::Configure(){

    ConfigureADC();
    ConfigureTrigger();

    for( int i=0; i<CosmoZParameter::NDAC; i++ ){
        const CosmoZDACParameter& d = param.dac[i];
        if( !d.enable )
            continue;
        std::ostringstream os;
        os << std::fixed << "dac " << i+1 << " func " << d.func << " freq " << d.freq << " ampl " << d.ampl
           << " offs " << d.offset << " duty " << d.duty << " load " << d.load << " on";
        Console( os.str() );
    }
    for( const string& cmd : param.setup_commands )
        Console( cmd );
}


void CosmoZDevice::StopDAC(){
    for( int i=0; i<CosmoZParameter::NDAC; i++ )
        if( param.dac[i].enable )
            Console( "dac "+std::to_string( i+1 )+" off" );
}


void CosmoZDevice::CheckBatch( double mhz, int bits ){
    std::ostringstream os;
    if( mhz>0 && std::abs( mhz-param.sampling_mhz )>0.01 )
        os << "the board samples at " << mhz << " MHz instead of " << param.sampling_mhz;
    else if( bits>0 && bits!=CosmoZParameter::ADC_BITS )
        os << "the board reports " << bits << "-bit samples instead of " << CosmoZParameter::ADC_BITS;
    if( !os.str().empty() )
        Warn( os.str() );
}


void CosmoZDevice::Warn( const string& s ){
    if( std::find( warned.begin(), warned.end(), s )!=warned.end() )
        return;
    warned.push_back( s );
    warnings += "WARNING: "+s+"\n";
}


string CosmoZDevice::TakeWarnings(){
    string s;
    s.swap( warnings );
    return s;
}


//======= agent ================================================================================

CosmoZAgentDevice::~CosmoZAgentDevice(){
    try{
        if( link )
            link->Write( "quit\n" );
    }
    catch( const std::exception& ){}
}


void CosmoZAgentDevice::Connect(){

    string agent = param.agent_path+" --stdio --console "+param.console_path;
    if( param.connection=="tcp" )
        link = CosmoZLink::OpenTCP( param.host, param.port>0 ? param.port : CSZ_AGENT_PORT, 5000 );
    else{
        link = OpenLink( "exec "+agent );
        if( param.connection=="serial" )    // the board logs in root on the USB-UART by itself
            link->Write( "\nstty raw -echo; "+agent+" 2>/dev/null; stty sane\n" );
    }

    // Skip whatever precedes the first frame, such as shell prompts on the serial line.
    const char magic[] = "CSZF";
    int matched = 0;
    for( int i=0; matched<4; i++ ){
        char c;
        link->Read( &c, 1, 8000 );
        matched = c==magic[matched] ? matched+1 : ( c==magic[0] ? 1 : 0 );
        if( i>65536 )
            throw std::runtime_error( "no cszagent at the other end" );
    }
    uint32_t head[2];       // type, length
    link->Read( head, sizeof( head ), 5000 );
    if( head[0]!=CSZ_FRAME_OK || head[1]>1024 )
        throw std::runtime_error( "unexpected greeting from cszagent" );
    string hello( head[1], '\0' );
    link->Read( &hello[0], hello.size(), 5000 );
    if( hello!="cszagent "+std::to_string( CSZ_PROTOCOL_VERSION ) )
        throw std::runtime_error( "incompatible agent on the board (\""+hello+"\"): rebuild cszagent" );
}


string CosmoZAgentDevice::ReadReply( vector<CosmoZWaveform>* events, int timeout_ms ){

    while( true ){
        CszFrameHeader f;
        link->Read( &f, sizeof( f ), timeout_ms );
        if( f.magic!=CSZ_FRAME_MAGIC || f.length>CSZ_MAX_PAYLOAD )
            throw std::runtime_error( "corrupted data from cszagent" );

        if( f.type==CSZ_FRAME_EVENT ){
            CszEventHeader h;
            if( f.length<sizeof( h ) )
                throw std::runtime_error( "corrupted event from cszagent" );
            link->Read( &h, sizeof( h ), timeout_ms );
            size_t nbytes = f.length-sizeof( h );
            if( uint64_t( h.nsamples )*CountBits( h.chmask )*sizeof( uint16_t )!=nbytes )
                throw std::runtime_error( "inconsistent event size from cszagent" );
            CosmoZWaveform w;
            w.samples.resize( nbytes/sizeof( uint16_t ) );
            link->Read( w.samples.data(), nbytes, timeout_ms );
            w.chmask = h.chmask;
            w.nsamples = h.nsamples;
            w.time48 = h.time48;
            w.time_valid = h.flags & CSZ_EVENT_TIME_VALID;
            w.pulse_info = h.flags & CSZ_EVENT_PULSE_INFO;
            w.height = h.height;
            w.area = h.area;
            w.pedestal = h.pedestal;
            w.trigger_length = h.trigger_length;
            if( events!=0 )
                events->push_back( std::move( w ) );
            continue;
        }

        if( f.length>( 1u<<20 ) )
            throw std::runtime_error( "corrupted data from cszagent" );
        string text( f.length, '\0' );
        link->Read( &text[0], text.size(), timeout_ms );
        if( f.type==CSZ_FRAME_OK )
            return text;
        throw std::runtime_error( "cszagent: "+text );
    }
}


string CosmoZAgentDevice::Command( const string& cmd, vector<CosmoZWaveform>* events, int timeout_ms ){
    link->Write( cmd+"\n" );
    return ReadReply( events, timeout_ms );
}


void CosmoZAgentDevice::ConfigureADC(){
    Command( "abort" );
    Command( "adc_freq "+std::to_string( param.sampling_mhz ) );
}


void CosmoZAgentDevice::ConfigureTrigger(){
    for( int i=0; i<CosmoZParameter::NCHANNEL; i++ ){
        const CosmoZChannelParameter& c = param.channel[i];
        std::ostringstream os;
        os << "trig " << i+1 << " " << c.trigger_type << " " << c.threshold << " " << c.global_event;
        Command( os.str() );
    }
    for( int i=0; i<CosmoZParameter::NEXTTRIG; i++ )
        Command( "exttrig "+std::to_string( i+1 )+" "+param.ext_trigger[i] );
    Command( string( "ortrig " )+( param.trigger_or ? "1" : "0" ) );
    Command( "pretrig "+std::to_string( param.pre_trig_sample )+" "+std::to_string( param.post_trig_sample )+" 1" );
}


bool CosmoZAgentDevice::Acquire( vector<CosmoZWaveform>& out ){
    std::ostringstream os;
    int timeout;
    if( param.mode==CosmoZParameter::EVENT ){
        os << "evcap " << Hex( param.GetChannelMask() ) << " " << param.event_batch_s << " seconds";
        timeout = param.event_batch_s*1000+10000;
    }
    else{
        os << "capture " << Hex( param.GetChannelMask() ) << " " << param.GetSamples()
           << ( param.auto_trigger ? " auto " : " normal " ) << param.sequence << " " << param.trigger_timeout_ms;
        timeout = param.trigger_timeout_ms+10000;
    }
    string reply = Command( os.str(), &out, timeout );
    if( Value( reply, "result" )!="success" )
        return false;
    CheckBatch( atof( Value( reply, "sampling_mhz" ).c_str() ), atoi( Value( reply, "resolution" ).c_str() ) );
    return true;
}


string CosmoZAgentDevice::Console( const string& args ){ return Command( "console "+args, 0, 15000 ); }

string CosmoZAgentDevice::FPGAVersion(){ return Value( Command( "info" ), "fpga_version" ); }

string CosmoZAgentDevice::Status(){ return Command( "status" ); }


//======= console ==============================================================================

void CosmoZConsoleDevice::Connect(){
    link = OpenLink( "exec /bin/sh" );
    // On a serial line the shell echoes its input and prints prompts; get rid of both.
    if( param.connection=="serial" )
        link->Write( "\nstty -echo; PS1=; PS2=\n" );
    int status = 0;
    Shell( "test -x "+param.console_path, 8000, &status );
    if( status!=0 )
        throw std::runtime_error( param.console_path+" not found on the board" );
}


// Runs one command line. The markers are written with quotes inside, so that an echo of the
// command itself is not mistaken for them.
vector<string> CosmoZConsoleDevice::Shell( const string& cmd, int timeout_ms, int* status ){
    link->Write( "echo __CSZ\"\"_BEGIN; "+cmd+" 2>&1 </dev/null; r=$?; echo; echo __CSZ\"\"_END_$r\n" );
    vector<string> lines;
    bool started = false;
    std::chrono::steady_clock::time_point deadline
        = std::chrono::steady_clock::now()+std::chrono::minutes( 5 );
    while( std::chrono::steady_clock::now()<deadline ){
        string line = link->ReadLine( timeout_ms );
        size_t end = line.find( "__CSZ_END_" );
        if( !started )
            started = line.find( "__CSZ_BEGIN" )!=string::npos;
        else if( end!=string::npos ){
            if( status!=0 )
                *status = atoi( line.c_str()+end+10 );
            return lines;
        }
        else
            lines.push_back( line );
    }
    throw std::runtime_error( "command on the board does not finish: "+cmd );
}


string CosmoZConsoleDevice::Console( const string& args ){
    int status = 0;
    string text;
    for( const string& l : Shell( param.console_path+" "+args, 15000, &status ) )
        text += l+"\n";
    if( status==126 || status==127 )
        throw std::runtime_error( "cannot run "+param.console_path+": "+Trim( text ) );
    return Trim( text );
}


void CosmoZConsoleDevice::ConfigureADC(){
    Console( "adc freq "+std::to_string( param.sampling_mhz ) );
    Console( "adc reset" );
    Shell( "sleep 0.1" );
}


void CosmoZConsoleDevice::ConfigureTrigger(){
    for( int i=0; i<CosmoZParameter::NCHANNEL; i++ ){
        const CosmoZChannelParameter& c = param.channel[i];
        std::ostringstream os;
        os << "trig " << i+1 << " " << c.trigger_type << " " << c.threshold << ( c.global_event ? " global" : " local" );
        Console( os.str() );
    }
    for( int i=0; i<CosmoZParameter::NEXTTRIG; i++ )
        Console( "trig ext"+std::to_string( i+1 )+" "+param.ext_trigger[i] );
    Console( param.trigger_or ? "trig or" : "trig and" );
    Console( "pretrig pre="+std::to_string( param.pre_trig_sample ) );
    Console( "pretrig post="+std::to_string( param.post_trig_sample ) );
    Console( "pretrig type=1" );        // fixed length
}


CosmoZWaveform CosmoZConsoleDevice::ParseCapture( const vector<string>& lines, double* mhz, int* bits ){

    CosmoZWaveform w;
    vector< vector<uint16_t> > rows;
    for( const string& line : lines ){
        if( line.compare( 0, 15, "#sampling_rate=" )==0 && mhz!=0 )
            *mhz = atof( line.c_str()+15 );
        else if( line.compare( 0, 12, "#resolution=" )==0 && bits!=0 )
            *bits = atoi( line.c_str()+12 );
        else if( line.compare( 0, 8, "#chmask=" )==0 )
            w.chmask = strtoul( line.c_str()+8, 0, 16 );
        else if( line.empty() || line.find_first_not_of( "0123456789 \t" )!=string::npos )
            continue;
        else{
            std::istringstream is( line );
            unsigned long index, v;
            if( !( is >> index ) )
                continue;
            vector<uint16_t> row;
            while( is >> v )
                row.push_back( v );
            if( index!=rows.size() || row.size()!=CountBits( w.chmask ) )
                throw std::runtime_error( "cannot interpret capture output \""+line+"\"" );
            rows.push_back( row );
        }
    }
    w.nsamples = rows.size();
    const size_t nch = CountBits( w.chmask );
    w.samples.resize( nch*rows.size() );
    for( size_t i=0; i<rows.size(); i++ )
        for( size_t k=0; k<nch; k++ )
            w.samples[k*rows.size()+i] = rows[i][k];
    return w;
}


vector<CosmoZWaveform> CosmoZConsoleDevice::ParseEventFile( const string& bytes ){

    const size_t FILE_HEADER = 448, CHUNK_HEADER = 128, EVENT_HEADER = 24;
    const unsigned char* b = reinterpret_cast<const unsigned char*>( bytes.data() );
    auto u16 = [b]( size_t at ){ return uint32_t( b[at] | ( b[at+1]<<8 ) ); };

    if( bytes.size()<FILE_HEADER || u16( 0 )!=0x21c5 )
        throw std::runtime_error( "not a Cosmo-Z event file" );
    vector<CosmoZWaveform> events;
    if( bytes.size()<FILE_HEADER+CHUNK_HEADER )
        return events;
    if( u16( FILE_HEADER )!=0xc0c5 )
        throw std::runtime_error( "unexpected layout of the Cosmo-Z event file" );

    for( size_t at = FILE_HEADER+CHUNK_HEADER; at+EVENT_HEADER<=bytes.size(); ){
        uint32_t id = u16( at ), n = u16( at+2 );
        if( ( id & 0xfe0f )!=1 )        // 0000000ccccc0001; anything else: padding after the last event
            break;
        if( at+EVENT_HEADER+2*size_t( n )>bytes.size() )
            break;
        CosmoZWaveform w;
        w.chmask = 1u<<( ( id>>4 )&0x1f );
        w.nsamples = n;
        w.time48 = u16( at+4 ) | uint64_t( u16( at+6 ) )<<16 | uint64_t( u16( at+8 ) )<<32;
        w.time_valid = w.pulse_info = true;
        w.height = u16( at+10 );
        w.area = u16( at+12 ) | u16( at+14 )<<16;
        w.pedestal = u16( at+16 );
        w.trigger_length = u16( at+18 );
        w.samples.resize( n );
        for( uint32_t i=0; i<n; i++ )
            w.samples[i] = u16( at+EVENT_HEADER+2*i );
        events.push_back( std::move( w ) );
        at += EVENT_HEADER+2*size_t( n );
    }
    return events;
}


static string DecodeBase64( const vector<string>& lines ){
    static const string alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    string out;
    uint32_t acc = 0;
    int bits = 0;
    for( const string& line : lines )
        for( char c : line ){
            size_t v = alphabet.find( c );
            if( c=='=' )
                continue;
            if( v==string::npos )
                throw std::runtime_error( "cannot read the event file: "+line );
            acc = acc<<6 | uint32_t( v );
            bits += 6;
            if( bits>=8 ){
                bits -= 8;
                out += char( ( acc>>bits )&0xff );
            }
        }
    return out;
}


bool CosmoZConsoleDevice::Acquire( vector<CosmoZWaveform>& out ){

    const string mask = " ch="+Hex( param.GetChannelMask() );

    if( param.mode==CosmoZParameter::EVENT ){
        // Events are only available as a file on the board; fetch it as text, which any link can carry.
        const string name = "saberdaq_events.tmp";
        const string path = param.data_dir+"/"+name;
        Shell( "rm -f "+path );
        string text = Console( "capture "+std::to_string( param.event_batch_s )+mask+" trig=mesunit file="+name );
        int status = 0;
        vector<string> lines = Shell( "base64 "+path, 15000, &status );
        Shell( "rm -f "+path );
        if( status!=0 )
            throw std::runtime_error( "event capture left no file on the board: "+text );
        vector<CosmoZWaveform> events = ParseEventFile( DecodeBase64( lines ) );
        std::move( events.begin(), events.end(), std::back_inserter( out ) );
        return true;
    }

    std::ostringstream os;
    os << "capture " << param.GetSamples() << mask;
    if( param.auto_trigger )
        os << " trig=auto";
    else
        os << " trig=normal timeout=" << param.trigger_timeout_ms;
    if( param.sequence>1 )
        os << " maxseq=" << param.sequence;

    std::chrono::steady_clock::time_point start = std::chrono::steady_clock::now();
    int status = 0;
    vector<string> lines = Shell( param.console_path+" "+os.str(), param.trigger_timeout_ms+15000, &status );
    double mhz = 0;
    int bits = 0;
    CosmoZWaveform all = ParseCapture( lines, &mhz, &bits );

    if( all.nsamples==0 ){
        // The message for a missing trigger is undocumented: recognize a timeout by its duration.
        double ms = std::chrono::duration<double, std::milli>( std::chrono::steady_clock::now()-start ).count();
        failures = !param.auto_trigger && ms>0.8*param.trigger_timeout_ms ? 0 : failures+1;
        if( failures>=5 ){
            string text;
            for( const string& l : lines )
                text += l+" ";
            throw std::runtime_error( "capture fails: "+Trim( text ) );
        }
        return false;
    }
    failures = 0;
    CheckBatch( mhz, bits );
    if( all.nsamples!=param.GetSamples()*param.sequence )
        throw std::runtime_error( "capture returned "+std::to_string( all.nsamples )+" samples" );

    const size_t n = param.GetSamples(), nch = CountBits( all.chmask );
    for( int s=0; s<param.sequence; s++ ){
        CosmoZWaveform w;           // the text output has no time stamp
        w.chmask = all.chmask;
        w.nsamples = n;
        for( size_t k=0; k<nch; k++ ){
            vector<uint16_t>::const_iterator first = all.samples.begin()+k*all.nsamples+s*n;
            w.samples.insert( w.samples.end(), first, first+n );
        }
        out.push_back( std::move( w ) );
    }
    return true;
}


string CosmoZConsoleDevice::FPGAVersion(){ return Console( "fpgav" ); }

string CosmoZConsoleDevice::Status(){ return Console( "xadc" ); }
