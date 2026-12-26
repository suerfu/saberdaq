// SaberSimDAQ: polaris DAQ module producing simulated V1720 events (NaI(Tl)-like pulses
// plus noise) in the real digitizer's data format. See SaberSimDAQ.h for the settings.

#include "SaberSimDAQ.h"

#include <algorithm>
#include <cmath>
#include <sstream>
#include <unistd.h>


extern "C" SaberSimDAQ* create_SaberSimDAQ(plrsController* c) { return new SaberSimDAQ(c);}

extern "C" void destroy_SaberSimDAQ(SaberSimDAQ* p) { delete p;}


SaberSimDAQ::SaberSimDAQ(plrsController* c) : plrsStateMachine(c) {
    next_addr = -1;
    event_counter = 0;
    total_event_number = 0;
}

SaberSimDAQ::~SaberSimDAQ() {
    FreeBuffers();
}

int SaberSimDAQ::GetNextModuleID() {
    if (next_addr < 0) {
        std::string path = "/module/" + GetModuleName() + "/";
        std::string next_module = cparser->GetString(path + "next_module", "");
        if (next_module == "")
            next_module = cparser->GetString(path + "next", "");
        if (next_module != "")
            next_addr = ctrl->GetIDByName(next_module);
        if (next_module == "" || next_addr < 0)
            next_addr = ctrl->GetIDByName(GetModuleName());
    }
    return next_addr;
}

void SaberSimDAQ::FreeBuffers() {
    void* rdo = PullFromBuffer();
    while (rdo != 0) {
        delete reinterpret_cast<SaberDAQData*>(rdo);
        rdo = PullFromBuffer();
    }
}

void SaberSimDAQ::Configure() {

    std::string path = "/module/" + GetModuleName() + "/";
    std::string sim = path + "simulation/";

    rate           = cparser->GetDouble(sim + "rate", 50.);
    baseline       = cparser->GetDouble(sim + "baseline", 3980.);
    noise          = cparser->GetDouble(sim + "noise", 1.5);
    decay_ns       = cparser->GetDouble(sim + "decay_ns", 250.);
    rise_ns        = cparser->GetDouble(sim + "rise_ns", 15.);
    if (!(rise_ns > 0 && decay_ns > 0 && rise_ns != decay_ns)) {
        // the pulse shape exp(-t/decay) - exp(-t/rise) is zero (or undefined) otherwise
        Print("simulation: rise_ns and decay_ns must be positive and different\n", ERR);
        SetStatus(ERROR);
        return;
    }
    polarity       = cparser->GetDouble(sim + "polarity", -1.) < 0 ? -1. : 1.;
    peak_amplitude = cparser->GetDouble(sim + "peak_amplitude", 600.);
    peak_fraction  = cparser->GetDouble(sim + "peak_fraction", 0.3);
    int seed       = cparser->GetInt(sim + "seed", 0);
    rng.seed(seed != 0 ? seed : std::random_device()());

    // Number of events: command-line option "event" or "e".
    bool found = false;
    total_event_number = cparser->GetInt("/cmdl/event", &found);
    if (!found)
        total_event_number = cparser->GetInt("/cmdl/e", &found);
    if (!found)
        total_event_number = 0;     // unlimited

    // Boards, exactly as SaberDAQ reads them.
    param_adc.clear();
    std::map< std::string, std::vector<std::string> > adcs = cparser->GetListOfParameters(path + "board");
    for (auto& adc : adcs) {
        std::string dirname = adc.first;
        if (dirname == path + "board*/")
            continue;
        if (!cparser->GetBool(dirname + "enable", false))
            continue;
        CAENV1720Parameter param;
        param.SetParamFromConfig(cparser, dirname);
        if (param.ch_enable_mask == 0) {
            Print("Board " + dirname + " has no enabled channel; skipped\n", INFO);
            continue;
        }
        if (!param.enable_custom_size) {
            Print("Board " + dirname
                  + ": set custom_size_enable = true and the trigger windows for simulation\n", ERR);
            SetStatus(ERROR);
            return;
        }
        param_adc.push_back(param);
    }

    if (param_adc.empty()) {
        Print("No enabled board found under " + path + "board*\n", ERR);
        SetStatus(ERROR);
        return;
    }

    // As SaberDAQ: send one template event to the next module and keep the other buffers.
    SaberDAQData* header_to_send = new SaberDAQData(param_adc, CAENV1495Parameter());
    header_to_send->SetTimeStamp(ctrl->GetTimeStamp());
    PushToBuffer(GetNextModuleID(), header_to_send);

    int self = ctrl->GetIDByName(GetModuleName());
    for (int i = 0; i < NBUFF - 1; i++)
        PushToBuffer(self, new SaberDAQData(param_adc, CAENV1495Parameter()));

    std::ostringstream ss;
    ss << "Simulating " << param_adc.size() << " board(s) at " << rate << " Hz\n";
    Print(ss.str(), INFO);

    event_counter = 0;
    next_addr = -1;
}

void SaberSimDAQ::Deconfigure() {
    FreeBuffers();
}

void SaberSimDAQ::Run() {

    if (total_event_number > 0 && event_counter >= total_event_number) {
        usleep(1000);
        return;
    }

    if (event_counter == 0)
        run_start = std::chrono::steady_clock::now();

    // Pace events to the configured rate.
    if (rate > 0) {
        double t = std::chrono::duration<double>(std::chrono::steady_clock::now() - run_start).count();
        if (event_counter > t * rate) {
            usleep(200);
            return;
        }
    }

    void* rdo = PullFromBuffer();
    if (rdo == 0) {
        no_buffer.Wait();       // all buffers are downstream: wait instead of spinning
        return;
    }
    no_buffer.Reset();

    SaberDAQData* data = reinterpret_cast<SaberDAQData*>(rdo);
    if (data->IsHeader()) {     // closing header of a previous run coming back
        delete data;
        return;
    }

    data->SetTimeStamp(ctrl->GetTimeStamp());
    data->SetEventIndex(event_counter);
    Fill(data);
    PushToBuffer(GetNextModuleID(), data);

    ++event_counter;
    // Ask the controller (module 0) to end the run.
    if (total_event_number > 0 && event_counter == total_event_number) {
        PushCommand(0, "max-evt");
        Print("Maximum event number reached.\n", INFO);
    }
}

void SaberSimDAQ::PostRun() {
    // Mark the end of the run for the recorders, as SaberDAQ does.
    SaberDAQData* evt = new SaberDAQData();
    evt->SetTimeStamp(ctrl->GetTimeStamp());
    PushToBuffer(GetNextModuleID(), evt);
}

// The pulse shape is a(exp(-t/decay) - exp(-t/rise)), normalized to a maximum of a, starting
// at the end of the pre-trigger window (with 8 ns jitter). The trigger time tag advances by
// the nominal event spacing (125 MHz counter).
void SaberSimDAQ::Fill(SaberDAQData* data) {

    std::normal_distribution<double> gauss(0., 1.);
    std::uniform_real_distribution<double> uni(0., 1.);

    // energy: photo peak (6% resolution) or a falling continuum
    double amp = uni(rng) < peak_fraction
        ? peak_amplitude * (1. + 0.06 / 2.355 * gauss(rng))
        : peak_amplitude * std::min(1., -0.25 * std::log(1. - 0.98 * uni(rng)));

    const double dt = 4.;   // ns per sample at 250 MS/s
    uint32_t ttt = static_cast<uint32_t>(event_counter * 125e6 / std::max(rate, 1.));

    for (unsigned int b = 0; b < data->size() && b < param_adc.size(); b++) {

        CAENV1720Parameter& p = param_adc[b];
        uint32_t* w = (*data)[b].GetBufferAddr();
        unsigned int nwords = (*data)[b].bytes() / 4;
        unsigned int nch = p.GetNChannelEnabled();
        unsigned int spc = p.GetChanSizeInSamp();

        // event header words as written by the V1720
        w[0] = 0xa0000000u | (nwords & 0x0fffffffu);
        w[1] = (p.ch_enable_mask & 0xffu) | ((b & 0x1fu) << 27);
        w[2] = static_cast<uint32_t>(event_counter & 0xffffffu);
        w[3] = ttt & 0x7fffffffu;

        double t0 = p.pre_trig_sample * dt + 8. * gauss(rng);     // pulse start with some jitter
        double norm = 0;    // normalize the two-exponential shape to peak 1
        {
            // time of the maximum of exp(-t/decay) - exp(-t/rise)
            double tp = rise_ns * decay_ns / (decay_ns - rise_ns) * std::log(decay_ns / rise_ns);
            norm = std::exp(-tp / decay_ns) - std::exp(-tp / rise_ns);
        }

        unsigned int k = 0;     // index of the enabled channel
        for (unsigned int ch = 0; ch < 8 && k < nch; ch++) {
            if ((p.ch_enable_mask & (0x1u << ch)) == 0)
                continue;
            double a = (k == 0 ? amp : 0.1 * amp);
            uint32_t* out = w + 4 + k * spc / 2;
            for (unsigned int i = 0; i < spc; i++) {
                double t = i * dt - t0;
                double s = t > 0 ? a * (std::exp(-t / decay_ns) - std::exp(-t / rise_ns)) / norm : 0.;
                double v = baseline + polarity * s + noise * gauss(rng);
                uint32_t adc = static_cast<uint32_t>(std::min(4095., std::max(0., std::round(v))));
                // two samples per word, the even one in the low half
                if (i % 2 == 0)
                    out[i / 2] = adc;
                else
                    out[i / 2] |= adc << 16;
            }
            ++k;
        }
    }
}
