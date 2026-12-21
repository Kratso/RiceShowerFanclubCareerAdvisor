// Hachimi load_libraries diagnostic for Global x64. No hooks or game writes.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cstdio>
#include <cstring>
#include <string>
#include <sstream>
#include <cstdint>
#include <stdexcept>
#include <filesystem>
#include <fstream>
#include <cmath>
#include <iomanip>

using P = void*;
using std::string;
namespace fs = std::filesystem;

// Resolve the game's exported IL2CPP interface only after the runtime loads.
#define API(X) \
 X(P,class_get_element_class,(P)) \
 X(unsigned,array_length,(P)) \
 X(unsigned,array_object_header_size,()) \
 X(P,domain_get,()) \
 X(P,thread_attach,(P)) \
 X(void,thread_detach,(P)) \
 X(P*,domain_get_assemblies,(P,size_t*)) \
 X(P,assembly_get_image,(P)) \
 X(const char*,image_get_name,(P)) \
 X(P,class_from_name,(P,const char*,const char*)) \
 X(P,class_get_parent,(P)) \
 X(P,class_get_field_from_name,(P,const char*)) \
 X(P,class_get_method_from_name,(P,const char*,int)) \
 X(const char*,class_get_name,(P)) \
 X(P,object_get_class,(P)) \
 X(P,object_unbox,(P)) \
 X(int,field_get_flags,(P)) \
 X(P,field_get_type,(P)) \
 X(int,type_get_type,(P)) \
 X(void,field_static_get_value,(P,P)) \
 X(void,field_get_value,(P,P,P)) \
 X(P,method_get_param,(P,unsigned)) \
 X(P,runtime_invoke,(P,P,P*,P*))


#define DECL(ret,name,args) static ret (*name) args;
API(DECL)
[[maybe_unused]] static void bind_api(HMODULE dll) {
#define BIND(ret,name,args) name=reinterpret_cast<decltype(name)>(GetProcAddress(dll,"il2cpp_" #name)); if(!name) throw "Missing API: " #name;
    API(BIND)
}

static const char* type_name(P obj) {
    return obj ? class_get_name(object_get_class(obj)) : "";
}
static bool is(P obj, const char* name) { return !strcmp(type_name(obj),name); }

static P field(P klass, const char* name, bool required=true) {
    for (;klass;klass=class_get_parent(klass)) {
        P f=class_get_field_from_name(klass,name);
        if (f) return f;
    }
    if (required) throw name;
    return nullptr;
}
static bool reference(P f) {
    int t=type_get_type(field_get_type(f));
    return t==0x12 || t==0x15 || t==0x1c || t==0x1d; // class, generic, object, array
}
static P singleton(P image,const char* name) {
    P klass=class_from_name(image,"Gallop",name);
    if (!klass) throw name;
    P f=field(klass,"_instance");
    if (!(field_get_flags(f)&16) || !reference(f)) throw name;
    P obj=nullptr;
    field_static_get_value(f,&obj);
    return obj;
}
static P ref(P obj,const char* name,bool required=true) {
    if (!obj) return nullptr;
    P f=field(object_get_class(obj),name,required);
    if (!f) return nullptr;
    if ((field_get_flags(f)&16) || !reference(f)) throw name;
    P value=nullptr;
    field_get_value(obj,f,&value);
    return value;
}
static int scalar(P obj,const char* name,bool flag=false) {
    if (!obj) throw name;
    P f=field(object_get_class(obj),name);
    if ((field_get_flags(f)&16) || type_get_type(field_get_type(f))!=(flag?2:8)) throw name;
    int value=0;
    field_get_value(obj,f,&value);
    return value;
}
// Only game getters and read-only lookups are called.
static P call(P obj,const char* name,int* arg=nullptr) {
    if (!obj) throw name;
    P method=class_get_method_from_name(object_get_class(obj),name,arg?1:0);
    if (!method || (arg && type_get_type(method_get_param(method,0))!=8)) throw name;
    P exception=nullptr,params[]={arg};
    P result=runtime_invoke(method,obj,arg?params:nullptr,&exception);
    if (exception) throw name;
    return result;
}
static int number(P obj,const char* name) {
    P value=call(obj,name);
    if (is(value,"Boolean")) return *static_cast<unsigned char*>(object_unbox(value));
    if (!is(value,"Int32")) throw name;
    return *static_cast<int*>(object_unbox(value));
}
static string parent(P v,P entry,P detail=nullptr) {
    if (!v) return "null";
    // Generic IsRental is false for friends. Use the actual selection source.
    bool guest=number(v,"get_IsOthers") || number(v,"get_IsRental");
    if (detail) {
        guest=guest || v==ref(detail,"_currentSelectedRentalCharacter",false)
                    || v==ref(detail,"_currentSelectedEventRentalCharacter",false);
    } else if (!guest) {
        guest=v==call(entry,"GetRentalTrainedChara");
    }
    std::ostringstream s;
    s<<"{\"id\":"<<number(v,"get_Id")<<",\"card\":"<<number(v,"get_CardId")
     <<",\"rank\":"<<number(v,"get_RankScore")<<",\"rental\":"<<guest<<"}";
    return s.str();
}
static string cards(P deck) {
    // Resolve the game's support records in slot order via its managed getters.
    P list=call(deck,"GetSupportCardDataList");
    int n=number(list,"get_Count");
    if (n<0 || n>6) throw "Unexpected support count";
    std::ostringstream s;
    s<<"[";
    for (int i=0;i<n;++i) {
        P card=call(list,"get_Item",&i);
        P master=card?call(card,"GetMasterSupportCard"):nullptr;
        if (card && !master) throw "Missing master support record";
        s<<(i?",":"")<<(master?scalar(master,"Id"):0);
    }
    s<<"]";
    return s.str();
}
// Retrieve the agenda from the active confirmation dialog. A missing dialog is
// different from an empty agenda. Never infer the active plan from preset #1.
static string races(P deck) {
    P a=ref(deck,"race_array");
    if (!a) return "[]";
    P element=class_get_element_class(object_get_class(a));
    if (!element || strcmp(class_get_name(element),"SingleModeReservedRace"))
        throw "Unexpected race array";
    unsigned count=array_length(a);
    if (count>128) throw "Invalid race count";
    const auto* rows=reinterpret_cast<P const*>(static_cast<const char*>(a)+array_object_header_size());
    std::ostringstream s;
    s<<"[";
    for(unsigned i=0;i<count;++i) {
        P race=rows[i];
        if (!race) throw "Race list updating";
        s<<(i?",":"")<<"["<<scalar(race,"year")<<","<<scalar(race,"program_id")<<"]";
    }
    s<<"]";
    return s.str();
}

static string agenda(P image) {
    P mgr=singleton(image,"DialogManager");
    if (!mgr) return "null";
    P dialogs=ref(mgr,"_dialogList");
    if (!dialogs) return "null";
    int n=number(dialogs,"get_Count");
    if (n<0 || n>64) throw "Unexpected dialog count";
    for(int i=0;i<n;++i) {
        P dialog=call(dialogs,"get_Item",&i);
        P data=ref(dialog,"_data",false);
        P action=ref(data,"RightButtonCallBack",false);
        P confirm=ref(action,"m_target",false);
        if (!is(confirm,"DialogSingleModeStartConfirmEntrySelectMode")) continue;
        P context=ref(ref(confirm,"_idleTab"),"_raceSelectContext");
        if (!context) return "null";
        P repo=call(context,"get_ReserveRepository");
        P entity=repo?call(repo,"GetActiveDeckEntity"):nullptr;
        P current=call(context,"get_CurrentReserveDeck");
        P editing=entity?call(entity,"get_DeckInfo"):nullptr;
        if (!editing && !current) return "null";
        std::ostringstream result;
        result<<"{\"races\":"<<races(editing?editing:current);
        if (entity) result<<",\"count\":"<<number(entity,"get_ReservedRaceCount");
        if (current && current!=editing) result<<",\"selection\":"<<races(current);
        result<<"}";
        return result.str();
    }
    return "null";
}

static float race_float(P reader,const char* name) {
    P f=field(object_get_class(reader),name);
    if ((field_get_flags(f)&16) || type_get_type(field_get_type(f))!=0x0c) throw name;
    float value=0;
    field_get_value(reader,f,&value);
    if (!std::isfinite(value)) throw name;
    return value;
}

// Hachimi Edge's RaceSimulateReader clock is already in scenario seconds.
// Only read the active replay. Never set game time or invoke seek operations.
static string race_clock(P image) {
    try {
        P klass=class_from_name(image,"Gallop","RaceManager");
        if (!klass) return {};
        P getter=class_get_method_from_name(klass,"get_Instance",0);
        if (!getter) return {};
        P exc=nullptr;
        P manager=runtime_invoke(getter,nullptr,nullptr,&exc);
        if (exc || !manager) return {};
        P horses=ref(manager,"_horseManager");
        if (!horses) return {};
        P base=object_get_class(horses);
        while (base && strcmp(class_get_name(base),"RaceHorseManagerReplay"))
            base=class_get_parent(base);
        if (!base) return {};
        P reader=ref(horses,"_reader");
        if (!reader || !ref(reader,"_simData")) return {};
        float current=race_float(reader,"_curTime");
        float finish=race_float(reader,"TopFinishTimeRaw");
        if (current<0 || finish<=0) return {};
        std::ostringstream s;
        s<<std::setprecision(9)<<",\"race\":{\"time\":"<<current<<",\"finish\":"<<finish<<"}";
        return s.str();
    } catch (const char*) { return {}; }
}

static string sample(P image) {
    P scene=singleton(image,"SceneManager");
    if (!scene) return "\"status\":\"Waiting for scene\"";
    P view=ref(scene,"_currentViewController");
    for(int depth=0;view && depth<=4 && !is(view,"SingleModeStartViewController");++depth) {
        if (is(view,"SingleModeSkillLearningViewController"))
            return "\"status\":\"Outside career setup\",\"skill_selection\":true";
        if (depth==4) break;
        view=ref(view,"<ChildCurrentController>k__BackingField",false);
    }
    if (!is(view,"SingleModeStartViewController")) return "\"status\":\"Outside career setup\"";
    P entry=call(view,"get_Entry");
    if (!entry) return "\"status\":\"Waiting for setup\"";
    P ui=ref(view,"_currentStepUI");
    const bool legacy=is(ui,"SingleModeStartStepSuccessionSelect");
    const bool equip=is(ui,"SingleModeStartStepEquipSelect");
    std::ostringstream out;
    out<<"\"status\":\"Live\",\"step\":\""<<(legacy?"Parents":equip?"Support deck":
        is(ui,"SingleModeStartStepCardSelect")?"Trainee":"Setup")<<"\"";
    // Each section is independent so a game update cannot silently turn a failed
    // read into an empty slot or prevent the other sections from being tested.
    auto add=[&](const char* key,auto read) {
        try {
            string value=read();
            out<<",\""<<key<<"\":"<<value;
        } catch(const char* reason) {
            out<<",\""<<key<<"Error\":\""<<reason<<"\"";
        }
    };
    add("trainee",[&]{return std::to_string(number(entry,"get_CardId"));});
    add("first",[&]{return parent(ref(entry,"SuccessionTrainedChara_First"),entry);});
    add("second",[&]{return parent(ref(entry,"SuccessionTrainedChara_Second"),entry);});
    add("friend",[&]{
        P info=ref(entry,"SelectFriendCardInfo");
        return std::to_string(info?scalar(info,"SupportCardId"):0);
    });
    if (legacy) add("preview",[&]() -> string {
        if (!scalar(ui,"_showDetail",true)) return "null";
        P detail=ref(ui,"_partsSuccessionDetail");
        return "{\"slot\":"+std::to_string(scalar(detail,"_isFirst",true)?1:2)+
               ",\"parent\":"+parent(call(detail,"get_CurrentSelectedCharacter"),entry,detail)+"}";
    });
    if (equip) add("deck",[&]{
        P panel=ref(ui,"_partsSupportCardDeck");
        int id=scalar(panel,"_currentDeckId");
        P work=singleton(image,"WorkDataManager");
        P decks=call(work,"get_SupportDeckData");
        P data=call(decks,"GetTempDeckData",&id);
        bool temp=data!=nullptr;
        if (!data) data=call(decks,"GetDeckData",&id);
        if (!data || number(data,"get_DeckId")!=id) throw "Deck unavailable";
        return "{\"id\":"+std::to_string(id)+",\"source\":\""+(temp?"Editing":"Saved")+
            "\",\"cards\":"+cards(data)+"}";
    });
    if (equip) add("agenda",[&]{return agenda(image);});
    return out.str();
}

#ifndef PROBE_TEST
static P game_image(P domain) {
    size_t count=0;
    P* assemblies=domain_get_assemblies(domain,&count);
    for(size_t i=0;i<count;++i) {
        P image=assembly_get_image(assemblies[i]);
        if (image && !_stricmp(image_get_name(image),"umamusume.dll")) return image;
    }
    return nullptr;
}

static string read_once(P domain,bool watch) {
    P thread=thread_attach(domain);
    if (!thread) throw "Unable to attach runtime thread";
    struct Detach { P t; ~Detach(){ thread_detach(t); } } detach{thread};
    P image=game_image(domain);
    if (!image) return "\"status\":\"Waiting for game assembly\"";
    string state=sample(image);
    if (watch) state+=race_clock(image);
    return state;
}

static bool enabled(const fs::path& path) {
    WIN32_FILE_ATTRIBUTE_DATA info{};
    if (!GetFileAttributesExW(path.c_str(),GetFileExInfoStandard,&info)) return false;
    FILETIME now;
    GetSystemTimeAsFileTime(&now);
    auto ticks=[](FILETIME t){return (uint64_t(t.dwHighDateTime)<<32)|t.dwLowDateTime;};
    return ticks(now)-ticks(info.ftLastWriteTime)<50000000;
}

static void publish(const fs::path& dir, const string& state) {
    fs::path temp=dir/L"live.tmp";
    std::ofstream file(temp,std::ios::trunc);
    file<<"{\"pid\":"<<GetCurrentProcessId()<<","<<state<<"}\n";
    file.close();
    if (file) MoveFileExW(temp.c_str(),(dir/L"live.json").c_str(),MOVEFILE_REPLACE_EXISTING);
}

static DWORD WINAPI worker(void*) {
    try {
        wchar_t base[32768];
        DWORD n=GetEnvironmentVariableW(L"LOCALAPPDATA",base,32768);
        if (!n || n>=32768) return 0;
        fs::path dir=fs::path(base)/L"RiceSetupProbe";
        const auto heartbeat=dir/L"viewer.active";
        const auto raceBeat=dir/L"race.active";
        // Give Unity time to initialize before calling any runtime exports.
        Sleep(15000);
        bool bound=false;
        string last;
        ULONGLONG sent=0;
        for (;;) {
            Sleep(last.find("\"race\":")!=string::npos?80:250);
            if (!enabled(heartbeat)) { last.clear(); Sleep(500); continue; }
            string state="\"status\":\"Waiting for Unity\"";
            try {
                if (auto dll=GetModuleHandleW(L"GameAssembly.dll")) {
                    if (!bound) { bind_api(dll); bound=true; }
                    if (P domain=domain_get()) state=read_once(domain,enabled(raceBeat));
                }
            } catch (const char* reason) {
                state=string("\"status\":\"Unavailable: ")+reason+"\"";
            }
            if (state!=last || GetTickCount64()-sent>=1000) {
                publish(dir,state);
                sent=GetTickCount64();
                last=state;
            }
        }
    } catch (...) { return 1; }
}

// Hachimi loads this library at game startup and keeps it for the process lifetime.
// Do not wait, touch the managed runtime or perform file IO under the loader lock.
BOOL WINAPI DllMain(HINSTANCE,DWORD reason,LPVOID) {
    if (reason==DLL_PROCESS_ATTACH) {
        wchar_t path[MAX_PATH]{};
        if (!GetModuleFileNameW(nullptr,path,MAX_PATH)) return TRUE;
        const wchar_t* name=wcsrchr(path,L'\\');
        if (name && !_wcsicmp(name+1,L"UmamusumePrettyDerby.exe")) {
            HANDLE thread=CreateThread(nullptr,0,worker,nullptr,0,nullptr);
            if (thread) CloseHandle(thread);
        }
    }
    return TRUE;
}
#endif
