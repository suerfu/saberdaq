// cszagent - runs on the Cosmo-Z / Cosmo-Z Mini and streams waveforms to saberdaq.
//
// It is a thin layer over the vendor's local API (cosmoz.h and libcszapi.a, both in /home/share
// of the board). Build and start it on the board, as root:
//
//     g++ -O2 -std=c++11 cszagent.cpp libcszapi.a -o cszagent
//     ./cszagent                      # TCP server on port 1070
//     ./cszagent --stdio              # one session on stdin/stdout (used through ssh or USB-UART)
//
// Options: --port N, --bind ADDRESS, --console PATH (default /cosmoz.elf).
// There is no authentication: use the TCP server on a private network only, or
// --bind 127.0.0.1 together with an ssh tunnel.
//
// The protocol is described in CosmoZProtocol.h. Must stay C++11 (old compiler on the board).

#include "cosmoz.h"
#include "CosmoZProtocol.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

// The trigger tutorial prints this constant as "EXTTRIGTYPEHIGH"; override it here
// (-DCSZ_EXTTRIG_HIGH=...) if your cosmoz.h spells it differently.
#ifndef CSZ_EXTTRIG_HIGH
    #define CSZ_EXTTRIG_HIGH EXTTRIGTYPE_HIGH
#endif

static const int NCH = 4;           // the Mini has 4 ADC channels
static const int EVENT_MAX = 16384; // samples; the longest event of the FPGA options is 8010

static std::string console_path = "/cosmoz.elf";

struct Disconnected {};


//------- output -------------------------------------------------------------------------------

static void write_all( int fd, const void* p, size_t n ){
    const char* c = static_cast<const char*>( p );
    while( n>0 ){
        ssize_t k = write( fd, c, n );
        if( k<0 && errno==EINTR )
            continue;
        if( k<=0 )
            throw Disconnected();
        c += k;
        n -= k;
    }
}

static void send_frame( int fd, uint32_t type, const void* a, size_t na, const void* b=0, size_t nb=0 ){
    CszFrameHeader h;
    h.magic = CSZ_FRAME_MAGIC;
    h.type = type;
    h.length = na+nb;
    write_all( fd, &h, sizeof( h ) );
    if( na ) write_all( fd, a, na );
    if( nb ) write_all( fd, b, nb );
}

static void send_text( int fd, uint32_t type, const std::string& s ){
    send_frame( fd, type, s.data(), s.size() );
}


//------- helpers ------------------------------------------------------------------------------

static void require( bool ok, const std::string& what ){
    if( !ok )
        throw std::runtime_error( what );
}

static TRIGTYPE trigger_type( const std::string& s ){
    if( s=="off" )     return TRIGTYPE_OFF;
    if( s=="upper" )   return TRIGTYPE_UPPER;
    if( s=="lower" )   return TRIGTYPE_LOWER;
    if( s=="rise" )    return TRIGTYPE_RISE;
    if( s=="fall" )    return TRIGTYPE_FALL;
    if( s=="cross" )   return TRIGTYPE_CROSS;
    if( s=="discri" )  return TRIGTYPE_DISCRI;
    if( s=="linkage" ) return TRIGTYPE_LINKAGE;
    throw std::runtime_error( "unknown trigger type "+s );
}

static EXTTRIGTYPE external_trigger_type( const std::string& s ){
    if( s=="off" )  return EXTTRIGTYPE_OFF;
    if( s=="rise" ) return EXTTRIGTYPE_RISE;
    if( s=="fall" ) return EXTTRIGTYPE_FALL;
    if( s=="high" ) return CSZ_EXTTRIG_HIGH;
    throw std::runtime_error( "unknown external trigger type "+s );
}

static const char* result_name( CAPTURE_RESULT r ){
    if( r==CAPRESULT_SUCCESS )         return "success";
    if( r==CAPRESULT_TRIGGER_TIMEOUT ) return "timeout";
    if( r==CAPRESULT_ABORTED )         return "aborted";
    if( r==CAPRESULT_ANOTHERRUN )      return "another capture is running";
    if( r==CAPRESULT_CORRUPTED )       return "data corrupted";
    return "data transfer too slow";
}

static std::string batch_summary( const CAPTURE_INFO& info, int events ){
    std::ostringstream os;
    os << "result=" << ( info.result==CAPRESULT_TRIGGER_TIMEOUT ? "timeout" : "success" )
       << " events=" << events
       << " sampling_mhz=" << info.sampling_rate
       << " resolution=" << info.resolution;
    return os.str();
}

// Runs "<console_path> args..." without a shell and returns its output.
static std::string run_console( const std::vector<std::string>& args ){
    int p[2];
    require( pipe( p )==0, "pipe failed" );
    std::vector<char*> argv;
    argv.push_back( const_cast<char*>( console_path.c_str() ) );
    for( size_t i=0; i<args.size(); i++ )
        argv.push_back( const_cast<char*>( args[i].c_str() ) );
    argv.push_back( 0 );
    pid_t pid = fork();
    if( pid==0 ){
        int null = open( "/dev/null", O_RDONLY );
        dup2( null, 0 );
        dup2( p[1], 1 );
        dup2( p[1], 2 );
        close( p[0] );
        close( p[1] );
        execv( argv[0], &argv[0] );
        _exit( 127 );
    }
    close( p[1] );
    std::string out;
    char buf[4096];
    ssize_t k;
    while( ( k = read( p[0], buf, sizeof( buf ) ) )>0 || ( k<0 && errno==EINTR ) )
        if( k>0 )
            out.append( buf, k );
    close( p[0] );
    int status = 0;
    require( pid>0 && waitpid( pid, &status, 0 )==pid, "cannot run "+console_path );
    require( !( WIFEXITED( status ) && WEXITSTATUS( status )==127 ), "cannot execute "+console_path );
    return out;
}


//------- acquisition --------------------------------------------------------------------------

// Oscilloscope mode: all selected channels simultaneously, started by the global trigger.
static std::string capture( int fd, uint32_t mask, int length, bool wait_trigger, int maxseq ){

    require( ( mask & ((1u<<NCH)-1) )==mask && mask!=0, "invalid channel mask" );
    require( length>0 && maxseq>0, "invalid length" );
    int nch = 0;
    for( int ch=0; ch<NCH; ch++ )
        nch += ( mask>>ch )&1;
    require( uint64_t( length )*maxseq*nch*2<=CSZ_MAX_PAYLOAD, "capture exceeds the 512 MB capture memory" );

    CAPTURE_INFO info = csz_capture_execute( mask, length, wait_trigger ? CAPTRIG_NORMAL : CAPTRIG_AUTO, maxseq );
    if( info.result==CAPRESULT_TRIGGER_TIMEOUT )
        return batch_summary( info, 0 );
    require( info.result==CAPRESULT_SUCCESS, std::string( "capture failed: " )+result_name( info.result ) );

    // The sequential mode stores maxseq waveforms back to back. Unwritten samples keep the
    // marker 0xffff, which a 14-bit ADC cannot produce, so that a short copy is noticed.
    const size_t total = size_t( length )*maxseq;
    const size_t alloc = std::max( total, size_t( std::max( info.length, 0 ) ) );
    std::vector< std::vector<uint16_t> > data;
    for( int ch=0; ch<NCH; ch++ ){
        if( ( ( mask>>ch )&1 )==0 )
            continue;
        data.push_back( std::vector<uint16_t>( alloc, 0xffff ) );
        csz_capture_datacopy( info, ch+1, &data.back()[0] );
        require( data.back()[total-1]!=0xffff, "the board returned fewer samples than requested" );
    }

    std::vector<uint16_t> out( size_t( nch )*length );
    for( int s=0; s<maxseq; s++ ){
        for( int k=0; k<nch; k++ )
            memcpy( &out[size_t( k )*length], &data[k][size_t( s )*length], length*sizeof( uint16_t ) );
        CszEventHeader h;
        memset( &h, 0, sizeof( h ) );
        h.time48 = info.start_time48;
        h.chmask = mask;
        h.nsamples = length;
        h.flags = s==0 ? CSZ_EVENT_TIME_VALID : 0;  // only the start of a sequence is time stamped
        send_frame( fd, CSZ_FRAME_EVENT, &h, sizeof( h ), &out[0], out.size()*sizeof( uint16_t ) );
    }
    return batch_summary( info, maxseq );
}

// Event mode: each channel is recorded on its own trigger, with pulse height, area and pedestal.
static std::string event_capture( int fd, uint32_t mask, int count, bool by_time ){

    require( ( mask & ((1u<<NCH)-1) )==mask && mask!=0, "invalid channel mask" );
    require( count>0, "invalid count" );
    CAPTURE_INFO info = csz_evcap_execute( mask, count, by_time ? CAPTRIG_MESUNIT : CAPTRIG_EVENT, NULL, NULL );
    if( info.result==CAPRESULT_TRIGGER_TIMEOUT )
        return batch_summary( info, 0 );
    require( info.result==CAPRESULT_SUCCESS, std::string( "event capture failed: " )+result_name( info.result ) );

    const int n = info.iteration;
    int sent = 0;
    std::vector<uint16_t> data( EVENT_MAX );
    for( int i=0; i<n; i++ ){
        EVHEADER_STR ev;
        if( !csz_evcap_get_next( &info, &ev, &data[0] ) )
            break;
        require( ev.length<=EVENT_MAX, "event too long" );
        if( ev.ch<1 || ev.ch>NCH )      // hdr.ch counts from 1 (CH1), as in the event tutorial
            throw std::runtime_error( "event with an unexpected channel number" );
        CszEventHeader h;
        memset( &h, 0, sizeof( h ) );
        h.time48 = ev.time48;
        h.chmask = 1u<<( ev.ch-1 );
        h.nsamples = ev.length;
        h.flags = CSZ_EVENT_TIME_VALID | CSZ_EVENT_PULSE_INFO;
        h.height = ev.plsh;
        h.area = ev.sum;
        h.pedestal = ev.ped;
        h.trigger_length = ev.meslen;
        send_frame( fd, CSZ_FRAME_EVENT, &h, sizeof( h ), &data[0], ev.length*sizeof( uint16_t ) );
        ++sent;
    }
    return batch_summary( info, sent );
}


//------- commands -----------------------------------------------------------------------------

static std::string execute( int fd, const std::string& line ){

    std::istringstream is( line );
    std::string cmd;
    is >> cmd;
    std::ostringstream os;

    if( cmd=="info" ){
        char version[16];
        snprintf( version, sizeof( version ), "%08X", unsigned( csz_fpga_version() ) );
        os << "fpga_version=" << version << " temperature=" << csz_xadc_tempe()
           << " pretrig_max=" << csz_pretrig_max();
    }
    else if( cmd=="status" ){       // temperature and, per channel, rate:pulse height:pedestal
        os << "temperature=" << csz_xadc_tempe();
        for( int ch=1; ch<=NCH; ch++ )
            os << " ch" << ch << "=" << csz_trig_rate( ch ) << ":" << csz_trig_pulseheight( ch )
               << ":" << csz_trig_pedestal( ch );
    }
    else if( cmd=="adc" ){          // present ADC values
        for( int ch=1; ch<=NCH; ch++ )
            os << ( ch>1 ? " " : "" ) << csz_adc_val( ch );
    }
    else if( cmd=="adc_freq" ){
        int mhz = 0;
        require( bool( is >> mhz ) && mhz>0, "usage: adc_freq MHz" );
        csz_adc_freq( mhz );
        csz_adc_reset();
        usleep( 100000 );           // the ADC data are valid again after about 100 ms
    }
    else if( cmd=="trig" ){         // trig CH TYPE VALUE[V] GLOBAL(0|1)
        int ch = 0, global = 0;
        std::string type, value;
        require( bool( is >> ch >> type >> value >> global ) && ch>=1 && ch<=NCH, "usage: trig CH TYPE VALUE GLOBAL" );
        bool ok;
        if( value[value.size()-1]=='V' )
            ok = csz_trig_set_voltage( ch, trigger_type( type ), atof( value.c_str() ) );
        else
            ok = csz_trig_set( ch, trigger_type( type ), atoi( value.c_str() ) );
        require( ok, "trigger setting rejected" );
        csz_trig_set_gcap( ch, global!=0 );
    }
    else if( cmd=="exttrig" ){      // exttrig 1-4 TYPE
        int n = 0;
        std::string type;
        require( bool( is >> n >> type ) && n>=1 && n<=4, "usage: exttrig 1-4 TYPE" );
        require( csz_exttrig_set( n-1, external_trigger_type( type ) ), "external trigger setting rejected" );
    }
    else if( cmd=="ortrig" ){
        int on = 0;
        require( bool( is >> on ), "usage: ortrig 0|1" );
        csz_trig_ortrig( on!=0 );
    }
    else if( cmd=="pretrig" ){      // pretrig PRE POST FIXED(0|1)
        int pre = 0, post = 0, fixed = 1;
        require( bool( is >> pre >> post >> fixed ) && pre>=0 && post>0, "usage: pretrig PRE POST FIXED" );
        if( pre>csz_pretrig_max() ){
            os << "pre-trigger of " << pre << " samples exceeds the maximum of " << csz_pretrig_max();
            throw std::runtime_error( os.str() );
        }
        require( csz_pretrig_set( pre ), "pre-trigger setting rejected" );
        require( csz_posttrig_set( post ), "post-trigger setting rejected" );
        csz_posttrig_fixed( fixed!=0 );
    }
    else if( cmd=="abort" )
        csz_capture_abort();
    else if( cmd=="capture" ){      // capture MASK LENGTH auto|normal MAXSEQ TIMEOUT_MS
        std::string mask, mode;
        int length = 0, maxseq = 1, timeout = 0;
        require( bool( is >> mask >> length >> mode >> maxseq >> timeout ) && ( mode=="auto" || mode=="normal" ),
                 "usage: capture MASK LENGTH auto|normal MAXSEQ TIMEOUT_MS" );
        csz_capture_timeout( timeout );
        return capture( fd, strtoul( mask.c_str(), 0, 0 ), length, mode=="normal", maxseq );
    }
    else if( cmd=="evcap" ){        // evcap MASK COUNT events|seconds
        std::string mask, unit;
        int count = 0;
        require( bool( is >> mask >> count >> unit ) && ( unit=="events" || unit=="seconds" ),
                 "usage: evcap MASK COUNT events|seconds" );
        return event_capture( fd, strtoul( mask.c_str(), 0, 0 ), count, unit=="seconds" );
    }
    else if( cmd=="console" ){      // functions without documented C API (DAC, ...)
        static const char* allowed[] = { "adc", "dac", "fpgav", "getstat", "histogram", "pretrig", "trig", "xadc" };
        std::vector<std::string> args;
        std::string a;
        while( is >> a )
            args.push_back( a );
        bool ok = false;
        for( size_t i=0; i<sizeof( allowed )/sizeof( allowed[0] ); i++ )
            ok = ok || ( !args.empty() && args[0]==allowed[i] );
        require( ok, "console command not allowed" );
        return run_console( args );
    }
    else
        throw std::runtime_error( "unknown command "+cmd );

    return os.str();
}

static void session( int in, int out ){
    std::ostringstream hello;
    hello << "cszagent " << CSZ_PROTOCOL_VERSION;
    send_text( out, CSZ_FRAME_OK, hello.str() );

    std::string buf;
    char tmp[1024];
    while( true ){
        size_t eol = buf.find( '\n' );
        if( eol==std::string::npos ){
            ssize_t k = read( in, tmp, sizeof( tmp ) );
            if( k<0 && errno==EINTR )
                continue;
            if( k<=0 || buf.size()>65536 )
                return;
            buf.append( tmp, k );
            continue;
        }
        std::string line = buf.substr( 0, eol );
        buf.erase( 0, eol+1 );
        if( !line.empty() && line[line.size()-1]=='\r' )
            line.erase( line.size()-1 );
        if( line=="quit" )
            return;
        try{
            send_text( out, CSZ_FRAME_OK, execute( out, line ) );
        }
        catch( const std::exception& e ){
            send_text( out, CSZ_FRAME_ERROR, e.what() );
        }
    }
}

static int serve( const char* address, int port ){
    int srv = socket( AF_INET, SOCK_STREAM, 0 );
    int one = 1;
    setsockopt( srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof( one ) );
    sockaddr_in a;
    memset( &a, 0, sizeof( a ) );
    a.sin_family = AF_INET;
    a.sin_port = htons( port );
    if( inet_pton( AF_INET, address, &a.sin_addr )!=1
        || bind( srv, reinterpret_cast<sockaddr*>( &a ), sizeof( a ) )!=0 || listen( srv, 1 )!=0 ){
        fprintf( stderr, "cszagent: cannot listen on %s:%d: %s\n", address, port, strerror( errno ) );
        return 1;
    }
    fcntl( srv, F_SETFD, FD_CLOEXEC );
    socklen_t alen = sizeof( a );
    getsockname( srv, reinterpret_cast<sockaddr*>( &a ), &alen );
    fprintf( stderr, "cszagent: listening on %s:%d\n", address, ntohs( a.sin_port ) );
    while( true ){
        int c = accept( srv, 0, 0 );
        if( c<0 )
            continue;
        fcntl( c, F_SETFD, FD_CLOEXEC );
        setsockopt( c, IPPROTO_TCP, TCP_NODELAY, &one, sizeof( one ) );
        setsockopt( c, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof( one ) );
        try{ session( c, c ); }
        catch( const Disconnected& ){}
        close( c );
    }
}

int main( int argc, char** argv ){
    bool stdio = false;
    int port = CSZ_AGENT_PORT;
    std::string address = "0.0.0.0";
    for( int i=1; i<argc; i++ ){
        std::string a = argv[i];
        if( a=="--stdio" )
            stdio = true;
        else if( a=="--port" && i+1<argc )
            port = atoi( argv[++i] );
        else if( a=="--bind" && i+1<argc )
            address = argv[++i];
        else if( a=="--console" && i+1<argc )
            console_path = argv[++i];
        else{
            fprintf( stderr, "usage: cszagent [--stdio | --port N --bind ADDRESS] [--console PATH]\n" );
            return 2;
        }
    }
    signal( SIGPIPE, SIG_IGN );

    // The vendor library prints messages to stdout; keep them out of the data stream.
    int out = dup( 1 );
    fcntl( out, F_SETFD, FD_CLOEXEC );
    dup2( 2, 1 );

    if( !csz_open( INTERFACE_ZYNQ, NULL ) ){
        fprintf( stderr, "cszagent: cannot open the Cosmo-Z driver (run as root on the board)\n" );
        return 1;
    }
    int rc = 0;
    if( stdio ){
        try{ session( 0, out ); }
        catch( const Disconnected& ){}
    }
    else
        rc = serve( address.c_str(), port );
    csz_close();
    return rc;
}
