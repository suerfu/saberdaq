// SaberDAQ: polaris DAQ module reading CAEN V1720 digitizers (and the V1495 trigger board)
// over VME. See SaberDAQ.h for the data flow and the configuration.

#include "SaberDAQ.h"
#include "SaberDAQData.h"
#include "SaberDAQHeader.h"
#include "plrsBackoff.h"

#include <algorithm>
#include <sstream>
#include <unistd.h>

using namespace std;

/// create method to return the DAQ object.
extern "C" SaberDAQ* create_SaberDAQ(plrsController* c) { return new SaberDAQ(c);}

/// destroy method.
extern "C" void destroy_SaberDAQ(SaberDAQ* p) { delete p;}


SaberDAQ::SaberDAQ(plrsController* ctrl) : plrsModuleDAQ(ctrl) {
    ext_trig_to_start = false;
    rand_trig = false;
    rand_trig_via_fpga = false;

    event_counter = 0;
    total_event_number = 0;

    next_addr = -1;
}

SaberDAQ::~SaberDAQ() {

    // Only the buffers that are back in this module's FIFO can be freed here.
    void* rdo = PullFromBuffer();
    while (rdo != 0) {
        delete reinterpret_cast<SaberDAQData*>(rdo);
        rdo = PullFromBuffer();
    }

    Print("SaberDAQ deleted\n", DETAIL);

}

int SaberDAQ::GetNextModuleID() {

    if (next_addr < 0) {
        string next_module = GetConfigParser()->GetString("/module/" + GetModuleName() + "/next_module", "");
            // if not found, returns default value of ""
        if (next_module != "") {
            next_addr = ctrl->GetIDByName(next_module);   // nonnegative if valid
        }
        if (next_module == "" || next_addr < 0) {
            Print("Next module not specified. Setting up loop-back.\n", INFO);
            next_addr = ctrl->GetIDByName(this->GetModuleName());
        }
    }

    return next_addr;
}

// Establish connection with the VME crate.
//
// First collects the connections declared under [module.daq.connectionN], then checks that
// the trigger board and every enabled ADC board refer to a declared connection (or declare
// a direct one), and finally opens every connection. Sets ERROR and returns at the first
// problem.
void SaberDAQ::Initialize() {

    Print("SaberDAQ initializing...\n", DETAIL);

    int32_t handle = -1;

    bool found = false;;

    // get all connection types (USB, optical link, daisy chain).
    Print("Checking VME connections.\n", DETAIL);

    map< string, vector<string> > connections = cparser->GetListOfParameters("/module/daq/connection");
    map< string, vector<string> >::iterator con_itr;

    for (con_itr = connections.begin(); con_itr != connections.end(); ++con_itr) {

        string key = con_itr->first;
        string vme_type = cparser->GetString(key + "type");

        if (vme_type == "vme_optical_link" || vme_type == "vme_usb") {

            // check if this is the first instance
            if (vme_connection.find(key) == vme_connection.end()) {

                VMEConnection value;
                value.type = vme_type;

                value.link_number = cparser->GetInt(key + "link_number", &found);
                if (!found) {
                    Print("Cannot find link_number for " + key + vme_type + "\n", ERR);
                    SetStatus(ERROR);
                    return;
                }

                value.board_number = cparser->GetInt(key + "board_number", &found);
                if (!found) {
                    Print("Cannot find board_number for " + key + vme_type + "\n", ERR);
                    SetStatus(ERROR);
                    return;
                }

                value.handle = -1;
                    // Connection is not established yet. Set it to -1.
                vme_connection[key] = value;
            }
        }
    }

    std::map<string, VMEConnection>::iterator itr;
    std::map<string, VMEConnection>::const_iterator citr;


    // **************************************************************
    //                          trigger
    // **************************************************************

    Print("Checking connect options for trigger.\n", DETAIL);

    bool trig_en = cparser->GetBool("/module/daq/logic_trigger/enable", &found);
    if (trig_en && found) {

        string type = cparser->GetString("/module/daq/logic_trigger/connect_via");
        citr = vme_connection.find("/module/daq/" + type + "/");

        if (type == "" || citr == vme_connection.end()) {
            Print("Trigger connection method unspecified.\n", ERR);
            SetStatus(ERROR);
            return ;
        }
    }

    // Number of events to take: command-line option "event" or "e"; unlimited otherwise.
    total_event_number = cparser->GetInt("/cmdl/event", &found);
    if (!found) {
        total_event_number = cparser->GetInt("/cmdl/e", &found);
        if (!found) {
            total_event_number = 0xffffffff;
        }
    }

    // ****************************************************************
    //                          ADC
    // ****************************************************************

    Print("Checking connect options for ADC.\n", DETAIL);

    map< string, vector<string> > adcs = cparser->GetListOfParameters("/module/daq/board");
    map< string, vector<string> >::iterator adc_itr;

    for (adc_itr = adcs.begin(); adc_itr != adcs.end(); ++adc_itr) {

        string dirname = adc_itr->first;
        if (dirname == "/module/daq/board*/")
            continue;   // defaults for all boards, not a board (skipped in Configure() too)

        // if board is enabled in the config file, check how it is connected
        bool adc_enabled = cparser->GetBool(dirname + "enable", false);

        if (adc_enabled) {

            string type = cparser->GetString(dirname + "connect_via");

            if (type == "") {
                Print("No connect option specified for " + dirname + "\n", ERR);
                SetStatus(ERROR);
                return;
            }

            else if (type == "direct") {
                VMEConnection value;
                value.type = "/direct" + dirname;

                value.link_number = cparser->GetInt(dirname + "link_number", &found);
                if (!found) {
                    Print("Cannot find link_number for " + dirname + "\n", ERR);
                    SetStatus(ERROR);
                    return;
                }

                value.board_number = cparser->GetInt(dirname + "board_number", &found);
                if (!found) {
                    Print("Cannot find board_number for " + dirname + "\n", ERR);
                    SetStatus(ERROR);
                    return;
                }

                value.handle = -1;
                vme_connection[dirname] = value;
                    // keyed by the board's own directory: each direct board has its own connection
            }

            else {
                citr = vme_connection.find("/module/daq/" + type + "/");

                if (citr == vme_connection.end()) {
                    Print(type + " not found in connections.\n", ERR);
                    SetStatus(ERROR);
                    return;
                }
            }
        }
    }

    Print("Initializing all connections.\n", DETAIL);

    for (map< string, VMEConnection >::iterator i = vme_connection.begin(); i != vme_connection.end(); ++i) {

        Print("Initializing " + (i->first) + " with " + (i->second).type + "\n", INFO);

        if ((i->second).type == "vme_usb") {
            Print("USB connecction", INFO);
            cout << cvUSB_A4818 << " " << ((i->second).link_number) << " "
                 << (i->second).board_number << endl;
            error_code = CAENVME_Init2(cvUSB_A4818, &((i->second).link_number),
                                       (i->second).board_number, &handle);
            // FIX ME: this is a temporary fix to deal with USB-A4818 case
        }
        else {
            Print("Optical link connecction", INFO);
            error_code = CAENVME_Init(cvV2718, (i->second).link_number, (i->second).board_number, &handle);
        }

        if (error_code == cvSuccess) {
            Print("Connection established.\n", DETAIL);
            (i->second).handle = handle;
        }
        else {
            Print("Failed to establish connection to VME crate : "
                  + string(CAENVME_DecodeError(error_code)) + "\n", ERR);
            SetStatus(ERROR);
            return;
        }

    }

}

// Configure the boards and the data buffers.
//
// Programs the periodic trigger settings, the V1495 (if enabled) and every enabled V1720
// with at least one channel (the CAENV1495 / CAENV1720 constructors write the parameters to
// the boards). Then sends the template event to the next module and puts the other
// NBUFF-1 buffers in this module's own FIFO.
void SaberDAQ::Configure() {

    Print("Configuring SaberDAQ.\n", DETAIL);

    bool found = false;;
    std::map<string, VMEConnection>::const_iterator citr;


    // ***************************************************************
    //                      Random trigger
    // ***************************************************************

    rand_trig = cparser->GetBool("/module/daq/periodic_trigger/enable", &found);

    if (rand_trig && found) {

        if (cparser->GetString("/module/daq/periodic_trigger/source") == "fpga") {
            rand_trig_via_fpga = true;
            //header_to_send->SetRandomTriggerSource("fpga");
        }
        else {
            //header_to_send->SetRandomTriggerSource("software");
            rand_trig_via_fpga = false;
        }

        rand_trig_period_ms = cparser->GetInt("/module/daq/periodic_trigger/period", &found);

        if (!found) {
            Print("Cannot find sampling period. Using default value (1000 ms).\n", ERR);
            rand_trig_period_ms = 1000;
        }

        //header_to_send->SetRandomTriggerPeriod( rand_trig_period_ms );

        Print("Periodic sampling enabled and configured.\n", DETAIL);
    }


    // **************************************************************
    //                          trigger
    // **************************************************************

    CAENV1495Parameter param;

    bool trig_en = cparser->GetBool("/module/daq/logic_trigger/enable", &found);

    if (trig_en && found) {

        // create and initialize trigger parameter object from configuration parser
        //
        param.SetParamFromConfig(cparser);

        string type = cparser->GetString("/module/daq/logic_trigger/connect_via");
        citr = vme_connection.find("/module/daq/" + type + "/");

        param_trig.push_back(param);
        v1495.push_back(CAENV1495((citr->second).handle, param));

    }
    else {
        // Keep default parameters so that param_trig[0] below is always valid.
        param_trig.push_back(param);
    }

    //header_to_send->AddTriggerParameter( param );

    Print("Trigger configured.\n", DETAIL);


    // ****************************************************************
    //                      ADC
    // ****************************************************************

    map< string, vector<string> > adcs = cparser->GetListOfParameters("/module/daq/board");
    map< string, vector<string> >::iterator adc_itr;

    for (adc_itr = adcs.begin(); adc_itr != adcs.end(); ++adc_itr) {

        string dirname = adc_itr->first;
        if (dirname == "/module/daq/board*/")
            continue;

        CAENV1720Parameter param;
        param.SetParamFromConfig(cparser, dirname);

        bool adc_enabled = cparser->GetBool(dirname + "enable", &found);

        if (adc_enabled && found) {

            if (param.ch_enable_mask > 0x0) {

                string type = cparser->GetString(dirname + "connect_via");
                if (type == "direct")
                    citr = vme_connection.find(dirname);
                else
                    citr = vme_connection.find("/module/daq/" + type + "/");

                if (citr == vme_connection.end()) {
                    Print("No VME connection for " + dirname + "\n", ERR);
                    SetStatus(ERROR);
                    return;
                }

                v1720.push_back(CAENV1720((citr->second).handle, param));

                // the constructor resets and configures the board; a board that did not
                // respond in time (see CAENV1720::GetMessage) cannot be used
                if (v1720.back().GetStatus() < 0) {
                    for (string m = v1720.back().GetMessage(); m != ""; m = v1720.back().GetMessage())
                        Print(m, ERR);
                    SetStatus(ERROR);
                    return;
                }

                param.board_fw_roc = v1720.back().GetROCFirmware();
                param.board_fw_amc = v1720.back().GetChannelAMCFirmware(0);
                param_adc.push_back(param);

                //cout << param.board_fw_roc << "\t" << param.board_fw_amc << endl;
                    // it's possible to have multiple channels having different AMC firmware
                    // such case will not be considered at the moment
                    // therefore, AMC firmware is at board level rather than channel level

                //for( uint32_t i=0; i<CAENV1720Parameter::NCHANNEL; i++){
                //    param.channel_param[i].amc_firmware = v1720.back().GetChannelAMCFirmware( i );
                //    cout << v1720.back().GetChannelAMCFirmware(i) << endl;
                //}
            }

            if (param.runmode == FIRST_TRIG_CON)
                ext_trig_to_start = true;

            //header_to_send->AddADCParameter( param );
        }

    }

    if (v1720.size() == 0 && v1495.size() == 0)
        Print("No digitizer or trigger is enabled in the configuration file.\n", INFO);
    else
        Print("ADC configured.\n", DETAIL);


    // **********************************************************************
    //       Share the header with other modules
    // **********************************************************************

    // The first buffer goes downstream as the template event (the recorders configure
    // their output from it); it then circulates like any other buffer.
    SaberDAQData* header_to_send = new SaberDAQData(param_adc, param_trig[0]);

    if (rand_trig) {

        if (rand_trig_via_fpga) {
            header_to_send->SetRandomTriggerSource("fpga");
        }
        else {
            header_to_send->SetRandomTriggerSource("software");
        }
        header_to_send->SetRandomTriggerPeriod(rand_trig_period_ms);
    }

    header_to_send->SetTimeStamp(ctrl->GetTimeStamp());

    PushToBuffer(GetNextModuleID(), header_to_send);

    for (int i = 0; i < NBUFF - 1; i++) {
        int id = ctrl->GetIDByName(this->GetModuleName());
        PushToBuffer(id, new SaberDAQData(param_adc, param_trig[0]));
    }

    Print("Data buffer configured.\n", DETAIL);

}

void SaberDAQ::Deconfigure() {

    DAQSTATE st = GetStatus();
    if (st != CONFIG)
        StopDAQ();

    param_trig.clear();
    param_adc.clear();

    v1495.clear();
    v1720.clear();

}

void SaberDAQ::Deinitialize() {

    Print("SaberDAQ cleaning up.\n", DETAIL);

    DAQSTATE st = GetStatus();
    if (st != INIT && st != CONFIG)
        StopDAQ();

    std::map< string, VMEConnection>::iterator itr;
    for (itr = vme_connection.begin(); itr != vme_connection.end(); ++itr) {
        if ((itr->second).handle >= 0) {
            CAENVME_End((itr->second).handle);
            itr->second.handle = -1;
        }
    }

    vme_connection.clear();

}

void SaberDAQ::StartDAQ() {

    Print("SaberDAQ starting...\n", INFO);

    for (std::vector<CAENV1495>::iterator itr = v1495.begin(); itr != v1495.end(); ++itr)
        itr->StartBoard();

    for (std::vector<CAENV1720>::iterator itr = v1720.begin(); itr != v1720.end(); ++itr) {
        itr->StartBoard();
        if (itr->GetStatus() < 0) {
            // not ready within the timeout: the board was not started
            for (string m = itr->GetMessage(); m != ""; m = itr->GetMessage())
                Print(m, ERR);
            SetStatus(ERROR);
            return;
        }
    }

    // Boards in FIRST_TRIG_CON run mode start acquiring at the first trigger they receive.
    if (ext_trig_to_start)
        for (std::vector<CAENV1495>::iterator itr = v1495.begin(); itr != v1495.end(); ++itr)
            itr->TriggerFPGA();

    trig_time_prev = std::chrono::steady_clock::now();
}

void SaberDAQ::StopDAQ() {

    Print("SaberDAQ stopping...\n", INFO);

    for (std::vector<CAENV1495>::iterator itr = v1495.begin(); itr != v1495.end(); ++itr)
        itr->StopBoard();

    for (std::vector<CAENV1720>::iterator itr = v1720.begin(); itr != v1720.end(); ++itr)
        itr->StopBoard();

}

// Read one event, if every board has one ready.
//
// Waits (with back-off) for a free buffer to come back from the end of the module chain,
// reads the event of board bd into board slot bd of the buffer, and pushes the buffer to
// the next module. A failed read sets ERROR; the buffer is then kept and the event not counted.
void SaberDAQ::Event() {

    if (GetState() != RUN || event_counter >= total_event_number)
        return;

    // if there is a board that has no event.
    for (unsigned int bd = 0; bd < v1720.size(); ++bd) {
        if (!v1720[bd].EventReady())
            return;
    }

    // At this point, there is at least 1 event in each board.

    void* vptr = 0;
    SaberDAQData* rdo = 0;

    // wait for a free buffer to come back from the last module
    plrsBackoff no_buffer;
    while (vptr == 0) {

        vptr = PullFromBuffer();

        if (vptr != 0) {
            break;
        }

        no_buffer.Wait();
    }

    // valid rdo

    rdo  = reinterpret_cast<SaberDAQData*>(vptr);

    rdo->SetTimeStamp(ctrl->GetTimeStamp());
    rdo->SetEventIndex(event_counter);

    for (unsigned int bd = 0; bd < v1720.size(); ++bd) {

        // if no event is read, raise error
        if (v1720[bd].ReadFIFO((*rdo)[bd].GetBufferAddr(), (*rdo)[bd].bytes()) == 0) {

            stringstream ss;
            ss << "Error : no event in board " << bd << "\n";

            Print(ss.str(), ERR);

            SetStatus(ERROR);

            // do not pass on (or count) a partly filled event: give the buffer back to this module
            PushToBuffer(ctrl->GetIDByName(GetModuleName()), rdo);
            return;
        }
    }

    PushToBuffer(GetNextModuleID(), rdo);
    rdo = 0;
    vptr = 0;

    ++event_counter;
}

// Issue the periodic trigger when it is due: through the V1495 if the source is "fpga",
// otherwise as a software trigger to every V1720.
void SaberDAQ::PreEvent() {

    if (UpdateTimeSinceLastTrigger() && GetState() == RUN) {

        if (rand_trig_via_fpga) {
            if (v1495.size() > 0)
                v1495[0].TriggerFPGA();
        }

        else {
            for (unsigned int bd = 0; bd < v1720.size(); bd++) {
                v1720[bd].SWTrigger();
            }
        }
    }
}

void SaberDAQ::PostEvent() {

    // Ask the controller (module 0) to end the run.
    if (event_counter == total_event_number) {
        PushCommand(0, "max-evt");
        Print("Maximum event number reached.\n", INFO);
        return;
    }
}

bool SaberDAQ::UpdateTimeSinceLastTrigger() {

    if (!rand_trig)
        return false;

    trig_time_cur = std::chrono::steady_clock::now();

    float diff = std::chrono::duration_cast< std::chrono::milliseconds >(
                     trig_time_cur - trig_time_prev).count();
        // time lapsed since last trigger in milliseconds

    if (diff > rand_trig_period_ms) {
        trig_time_prev = trig_time_cur;
        return true;
    }

    return false;
}

void SaberDAQ::PreRun() {
    StartDAQ();
}

void SaberDAQ::Run() {

    // Poll the boards as fast as possible while events come in. When no event was read,
    // wait a little longer each time (up to 1 ms) instead of polling the VME bus at 100% CPU;
    // the boards keep storing triggers in their own memory meanwhile.
    plrsBackoff idle;

    while (GetState() == RUN) {
        unsigned int before = event_counter;
        PreEvent();
        Event();
        PostEvent();
        if (event_counter != before)
            idle.Reset();
        else
            idle.Wait();
    }

}

// PostRun, called when the entire run is finished.
// To mark the end of the run, an empty data object (no board data, so IsHeader() is true)
// is created and sent to the other modules to indicate that no further data will follow.
//
void SaberDAQ::PostRun() {

    SaberDAQData* evt = new SaberDAQData();

    evt->SetTimeStamp(ctrl->GetTimeStamp());

    PushToBuffer(GetNextModuleID(), evt);

    StopDAQ();
}
