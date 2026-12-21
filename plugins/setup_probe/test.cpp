#define PROBE_TEST
#include "probe.cpp"
#include <map>
#include <iostream>
struct Obj {
    const char* type;
    std::map<string,Obj*> fields;
    int val;
    Obj(const char* type,int n=0): type(type),val(n) {}
};
static Obj manager("DialogManager");
static Obj raceManager("RaceManager");
static Obj scene("SceneManager"), work("WorkDataManager"), *lookup;
static Obj* obj(P p){return static_cast<Obj*>(p);}
static Obj list("List"),countCards("Int32",5),support[5]={"Support","Support","Support","Support","Support"};
static Obj ids[5]={{"Int32",30137},{"Int32",30052},{"Int32",30067},{"Int32",30032},{"Int32",30092}};
int main(){
    object_get_class=[](P p){return p;};
    class_get_name=[](P p){return obj(p)->type;};
    class_from_name=[](P,const char*,const char* n)->P{
        if(!strcmp(n,"RaceManager")) return &raceManager;
        if(!strcmp(n,"DialogManager")) return &manager;
        return !strcmp(n,"SceneManager")?&scene:&work;
    };
    class_get_parent=[](P)->P{return nullptr;};
    class_get_field_from_name=[](P p,const char* n)->P{
        if(!strcmp(n,"_instance")) return p;
        auto& m=obj(p)->fields;
        return m.count(n)?&m[n]:nullptr;
    };
    field_get_flags=[](P p){return p==&scene||p==&work||p==&manager?16:0;};
    field_get_type=[](P p)->P{return p;};
    type_get_type=[](P p){
        if(!p) return 8;
        if(p==&scene||p==&work||p==&manager) return 18;
        auto v=*static_cast<Obj**>(p);
        return is(v,"Int32")?8:is(v,"Boolean")?2:is(v,"Single")?12:18;
    };
    field_static_get_value=[](P f,P dst){*static_cast<P*>(dst)=f;};
    field_get_value=[](P,P f,P dst){
        auto v=*static_cast<Obj**>(f);
        if(type_get_type(f)==18) *static_cast<P*>(dst)=v;
        else if(type_get_type(f)==12) *static_cast<float*>(dst)=v->val/100.f;
        else *static_cast<int*>(dst)=v->val;
    };
    class_get_method_from_name=[](P p,const char* name,int)->P{
        lookup=obj(p);
        return lookup->fields.count(name)?&lookup->fields[name]:nullptr;
    };
    method_get_param=[](P,unsigned)->P{return nullptr;};
    runtime_invoke=[](P method,P obj_,P* args,P*)->P{if(obj_==&list && args){int i=*static_cast<int*>(args[0]);return ids[i].val?&support[i]:nullptr;}return *static_cast<Obj**>(method);};
    object_unbox=[](P p)->P{return &obj(p)->val;};
    Obj horses("RaceHorseManagerReplay"), reader("RaceSimulateReader"), sim("RaceSimulateData"),
        current("Single",1250), finish("Single",9225);
    raceManager.fields={{"get_Instance",&raceManager},{"_horseManager",&horses}};
    horses.fields["_reader"]=&reader;
    reader.fields={{"_curTime",&current},{"TopFinishTimeRaw",&finish},{"_simData",&sim}};
    if (race_clock(nullptr)!=",\"race\":{\"time\":12.5,\"finish\":92.25}") return 1;
    current.val=0;
    if (race_clock(nullptr).find("\"time\":0,")==string::npos) return 1;
    current.type="Int32";
    if (!race_clock(nullptr).empty()) return 1;
    current.type="Single";
    horses.fields["_reader"]=nullptr;
    if (!race_clock(nullptr).empty()) return 1;
    list.fields={{"get_Count",&countCards},{"get_Item",nullptr}};
    for(int i=0;i<5;i++) support[i].fields={{"GetMasterSupportCard",&support[i]},{"Id",&ids[i]}};
    Obj hub("Hub"),ctl("SingleModeStartViewController"),entry("EntryInfo"),
        ui("SingleModeStartStepSuccessionSelect"),detail("Detail"),v("Veteran"),
        yes("Boolean",1),no("Boolean",0),id("Int32",8460),card("Int32",106801),
        rank("Int32",16920),runner("Int32",100501),friendCard("Int32",30116),
        info("Friend"),panel("Panel"),deckId("Int32",2),decks("Decks"),deck("Deck");
    manager.fields["_dialogList"]=nullptr;
    scene.fields["_currentViewController"]=&hub;
    std::cout<<sample(nullptr)<<"\n";
    Obj shop("SingleModeSkillLearningViewController");
    hub.fields["<ChildCurrentController>k__BackingField"]=&shop;
    if (sample(nullptr).find("\"skill_selection\":true")==string::npos) return 1;
    hub.fields["<ChildCurrentController>k__BackingField"]=&ctl;
    ctl.fields={{"get_Entry",&entry},{"_currentStepUI",&ui}};
    entry.fields={{"get_CardId",&runner},{"SuccessionTrainedChara_First",nullptr},
        {"SuccessionTrainedChara_Second",nullptr},{"SelectFriendCardInfo",nullptr}};
    ui.fields={{"_showDetail",&no},{"_partsSuccessionDetail",&detail}};
    std::cout<<sample(nullptr)<<"\n";
    v.fields={{"get_Id",&id},{"get_CardId",&card},{"get_RankScore",&rank},{"get_IsRental",&no},{"get_IsOthers",&no}};
    detail.fields={{"_isFirst",&yes},{"get_CurrentSelectedCharacter",&v}};
    ui.fields["_showDetail"]=&yes;
    std::cout<<sample(nullptr)<<"\n";
    entry.fields["GetRentalTrainedChara"]=nullptr;
    entry.fields["SuccessionTrainedChara_First"]=&v;
    info.fields["SupportCardId"]=&friendCard;
    entry.fields["SelectFriendCardInfo"]=&info;
    ui.type="SingleModeStartStepEquipSelect";
    ui.fields["_partsSupportCardDeck"]=&panel;
    panel.fields["_currentDeckId"]=&deckId;
    work.fields["get_SupportDeckData"]=&decks;
    decks.fields={{"GetTempDeckData",&deck},{"GetDeckData",&deck}};
    deck.fields={{"get_DeckId",&deckId},{"GetSupportCardDataList",&list}};
    std::cout<<sample(nullptr)<<"\n";
    decks.fields["GetTempDeckData"]=nullptr;
    ids[3].val=0;
    entry.fields["GetRentalTrainedChara"]=&v;
    std::cout<<sample(nullptr)<<"\n";
    entry.fields.erase("SuccessionTrainedChara_First");
    std::cout<<sample(nullptr)<<"\n";
}
