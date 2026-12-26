// SIMULATION of the vendor's cosmoz.h, for testing cszagent and saberdaq without a Cosmo-Z.
//
// NOT the vendor's file: it declares only the functions cszagent uses, as described in the public
// tutorials (https://www.cosmoz.jp/tutorial/), and generates artificial pulses. Enum values and
// structure layouts are arbitrary. On the board, build with the vendor's header instead.
//
// Simulated input: every channel sits at 8192+100*CH counts with 2 counts RMS noise; negative
// exponential pulses (CH1 1000-3000 counts, other channels a quarter of it) arrive at
// CSZ_SIM_RATE Hz (environment, default 200). Channels with a trigger type other than "off" and
// the external trigger inputs all fire on these pulses; in event mode CH2-CH4 do so only for the
// larger half of them, unless set to "linkage".

#ifndef COSMOZ_SIM_H
    #define COSMOZ_SIM_H 1

#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <random>
#include <vector>

typedef int BOOL;
enum INTERFACE_PORT { INTERFACE_ZYNQ = 1, INTERFACE_TCPIP = 2 };
enum TRIGTYPE { TRIGTYPE_OFF, TRIGTYPE_UPPER, TRIGTYPE_LOWER, TRIGTYPE_RISE, TRIGTYPE_FALL, TRIGTYPE_CROSS,
                TRIGTYPE_DISCRI, TRIGTYPE_LINKAGE, TRIGTYPE_USER };
enum EXTTRIGTYPE { EXTTRIGTYPE_OFF, EXTTRIGTYPE_RISE, EXTTRIGTYPE_FALL, EXTTRIGTYPE_HIGH };
enum CAPTURE_TRIGGER { CAPTRIG_AUTO, CAPTRIG_NORMAL, CAPTRIG_MESUNIT, CAPTRIG_EVENT, CAPTRIG_LAST };
enum CAPTURE_RESULT { CAPRESULT_SUCCESS, CAPRESULT_ABORTED, CAPRESULT_ERROR, CAPRESULT_ANOTHERRUN,
                      CAPRESULT_TRIGGER_TIMEOUT, CAPRESULT_CORRUPTED };

struct CAPTURE_INFO {
    CAPTURE_RESULT result;
    uint32_t chmask;
    int length, iteration, maxseq, resolution, mesp;
    double sampling_rate;
    uint64_t start_time48;
};

struct EVHEADER_STR {
    int evcount;
    uint16_t hdr, ch, length;
    uint64_t time48;
    uint16_t plsh;
    uint32_t sum;
    uint16_t ped, meslen;
};

typedef void (*CALLBACK_EVENTCAP)( void* );

namespace cszsim {

struct State {
    int freq, pre, post, timeout;
    bool ortrig;
    TRIGTYPE trig[4];
    EXTTRIGTYPE ext[4];
    double rate;
    std::mt19937 rng;
    std::vector< std::vector<uint16_t> > scope;                             // [channel][sample]
    std::vector< std::pair< EVHEADER_STR, std::vector<uint16_t> > > events;
    State() : freq( 125 ), pre( 16 ), post( 100 ), timeout( 0 ), ortrig( false ), rate( 200 ), rng( 1 ){
        std::fill( trig, trig+4, TRIGTYPE_OFF );
        std::fill( ext, ext+4, EXTTRIGTYPE_OFF );
        if( getenv( "CSZ_SIM_RATE" ) )
            rate = atof( getenv( "CSZ_SIM_RATE" ) );
    }
};

inline State& state(){ static State s; return s; }

inline uint64_t now48(){
    timespec t;
    clock_gettime( CLOCK_MONOTONIC, &t );
    return ( uint64_t( t.tv_sec )*100000000u+t.tv_nsec/10 ) & 0xffffffffffffull;
}

inline bool armed(){
    State& s = state();
    for( int i=0; i<4; i++ )
        if( s.trig[i]!=TRIGTYPE_OFF || s.ext[i]!=EXTTRIGTYPE_OFF )
            return true;
    return false;
}

inline double wait(){ return std::exponential_distribution<double>( state().rate )( state().rng ); }

inline double amplitude(){ return 1000+2000*std::uniform_real_distribution<double>()( state().rng ); }

// pulse at sample t0 (negative t0: noise only)
inline std::vector<uint16_t> waveform( int ch, int n, int t0, double amp ){
    State& s = state();
    std::normal_distribution<double> noise( 0, 2 );
    std::vector<uint16_t> w( n );
    for( int i=0; i<n; i++ ){
        double v = 8192+100*( ch+1 )+noise( s.rng );
        if( t0>=0 && i>=t0 )
            v -= ( ch==0 ? amp : amp/4 )*exp( -( i-t0 )*1000./s.freq/250. );
        w[i] = uint16_t( std::min( 16383., std::max( 0., v ) ) );
    }
    return w;
}

inline CAPTURE_INFO info( uint32_t mask, int length, int maxseq ){
    CAPTURE_INFO i;
    memset( &i, 0, sizeof( i ) );
    i.result = CAPRESULT_SUCCESS;
    i.chmask = mask;
    i.length = length;
    i.maxseq = maxseq;
    i.resolution = 14;
    i.sampling_rate = state().freq;
    i.start_time48 = now48();
    return i;
}

}

inline BOOL csz_open( INTERFACE_PORT, const char* ){ return 1; }
inline void csz_close(){}
inline uint32_t csz_fpga_version(){ return 0x23070908; }
inline double csz_xadc_tempe(){ return 60.5; }
inline uint32_t csz_adc_val( int ch ){ return cszsim::waveform( ch-1, 1, -1, 0 )[0]; }
inline void csz_adc_freq( int mhz ){ cszsim::state().freq = mhz; }
inline void csz_adc_reset(){}

inline BOOL csz_trig_set( int ch, TRIGTYPE t, int ){ cszsim::state().trig[ch-1] = t; return 1; }
inline BOOL csz_trig_set_voltage( int ch, TRIGTYPE t, double ){ return csz_trig_set( ch, t, 0 ); }
inline void csz_trig_set_gcap( int, BOOL ){}
inline BOOL csz_exttrig_set( int ch, EXTTRIGTYPE t ){ cszsim::state().ext[ch] = t; return 1; }
inline void csz_trig_ortrig( BOOL on ){ cszsim::state().ortrig = on; }
inline int csz_trig_rate( int ch ){ return cszsim::state().trig[ch-1]!=TRIGTYPE_OFF ? int( cszsim::state().rate ) : 0; }
inline int csz_trig_pulseheight( int ){ return 2000; }
inline int csz_trig_pedestal( int ch ){ return 8192+100*ch; }
inline BOOL csz_pretrig_set( int n ){ cszsim::state().pre = n; return 1; }
inline int csz_pretrig_max(){ return 255; }
inline BOOL csz_posttrig_set( int n ){ cszsim::state().post = n; return 1; }
inline void csz_posttrig_fixed( BOOL ){}

inline void csz_capture_abort(){}
inline void csz_capture_timeout( int ms ){ cszsim::state().timeout = ms; }

inline CAPTURE_INFO csz_capture_execute( uint32_t mask, int length, CAPTURE_TRIGGER type, int maxseq ){
    cszsim::State& s = cszsim::state();
    maxseq = std::max( maxseq, 1 );
    s.scope.assign( 4, std::vector<uint16_t>() );
    double waited = 0;
    CAPTURE_INFO info = cszsim::info( mask, length, maxseq );
    for( int q=0; q<maxseq; q++ ){
        double amp = cszsim::amplitude();
        if( type==CAPTRIG_NORMAL ){
            double t = cszsim::armed() ? cszsim::wait() : 1e9;
            waited += t;
            if( s.timeout>0 && waited*1000>s.timeout ){
                usleep( s.timeout*1000 );
                info.result = CAPRESULT_TRIGGER_TIMEOUT;
                return info;
            }
            usleep( useconds_t( std::min( t, 1. )*1e6 ) );
        }
        if( q==0 )
            info.start_time48 = cszsim::now48();
        for( int ch=0; ch<4; ch++ ){
            std::vector<uint16_t> w = cszsim::waveform( ch, length, type==CAPTRIG_NORMAL ? s.pre : -1, amp );
            s.scope[ch].insert( s.scope[ch].end(), w.begin(), w.end() );
        }
    }
    return info;
}

inline void csz_capture_datacopy( CAPTURE_INFO, int ch, uint16_t* p ){
    const std::vector<uint16_t>& w = cszsim::state().scope[ch-1];
    std::copy( w.begin(), w.end(), p );
}

inline CAPTURE_INFO csz_evcap_execute( uint32_t mask, int count, CAPTURE_TRIGGER type, CALLBACK_EVENTCAP, void* ){
    cszsim::State& s = cszsim::state();
    CAPTURE_INFO info = cszsim::info( mask, s.pre+s.post, 1 );
    s.events.clear();
    double t = 0;
    while( cszsim::armed() ){
        t += cszsim::wait()+( s.pre+s.post )/( s.freq*1e6 );
        if( type==CAPTRIG_MESUNIT && t>count )
            break;
        double amp = cszsim::amplitude();
        for( int ch=0; ch<4; ch++ ){
            if( ( ( mask>>ch )&1 )==0 || s.trig[ch]==TRIGTYPE_OFF )
                continue;
            if( ch>0 && s.trig[ch]!=TRIGTYPE_LINKAGE && amp<2000 )
                continue;       // the smaller copy stays below the channel's own threshold
            EVHEADER_STR h;
            memset( &h, 0, sizeof( h ) );
            h.evcount = s.events.size();
            h.ch = ch+1;
            h.length = s.pre+s.post;
            h.time48 = info.start_time48+uint64_t( t*1e8 );
            h.plsh = uint16_t( ch==0 ? amp : amp/4 );
            h.sum = h.plsh*10u;
            h.ped = csz_trig_pedestal( ch+1 );
            h.meslen = 10;
            s.events.push_back( std::make_pair( h, cszsim::waveform( ch, h.length, s.pre, amp ) ) );
        }
        if( type==CAPTRIG_EVENT && int( s.events.size() )>=count )
            break;
    }
    usleep( useconds_t( std::min( type==CAPTRIG_MESUNIT ? double( count ) : t, 10. )*1e6 ) );
    info.iteration = s.events.size();
    return info;
}

inline BOOL csz_evcap_get_next( CAPTURE_INFO* info, EVHEADER_STR* h, uint16_t* data ){
    std::vector< std::pair< EVHEADER_STR, std::vector<uint16_t> > >& ev = cszsim::state().events;
    if( info->mesp>=int( ev.size() ) )
        return 0;
    *h = ev[info->mesp].first;
    std::copy( ev[info->mesp].second.begin(), ev[info->mesp].second.end(), data );
    ++info->mesp;
    return 1;
}

#endif
