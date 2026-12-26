#include "save_archive.h"
#include <cstring>
namespace flash {
std::string sidecar_path(const std::string& path){
    // Inspect only the ASCII suffix: GB18030 filenames may contain a 0x5c
    // trail byte which must not be mistaken for a directory separator.
    size_t n=path.size();
    if(n>=4 && path[n-4]=='.' && (path[n-3]=='s'||path[n-3]=='S') &&
       (path[n-2]=='w'||path[n-2]=='W') && (path[n-1]=='f'||path[n-1]=='F'))
        return path.substr(0,n-4)+".sav";
    return path+".sav";
}
static uint32_t crc(const uint8_t* p,size_t n){uint32_t c=~0u;while(n--){c^=*p++;for(unsigned i=0;i<8;i++)c=(c>>1)^((0u-(c&1))&0xedb88320u);}return ~c;}
static uint32_t word(const uint8_t* p){return uint32_t(p[0])|(uint32_t(p[1])<<8)|(uint32_t(p[2])<<16)|(uint32_t(p[3])<<24);}
static void append(SaveArchive::Bytes& out,uint32_t v){for(unsigned i=0;i<4;i++)out.push_back(uint8_t(v>>(8*i)));}
bool SaveArchive::decode(const Bytes& in){
    if(in.size()<16 || in.size()>limit || memcmp(in.data(),"H1SV",4) || word(in.data()+4)!=1 || word(in.data()+8)>4096 || word(in.data()+12)!=crc(in.data()+16,in.size()-16))return false;
    std::map<std::string,Bytes> parsed;size_t at=16;unsigned count=word(in.data()+8);
    for(unsigned i=0;i<count;i++){
        if(in.size()-at<8)return false;
        unsigned key=word(in.data()+at),size=word(in.data()+at+4);at+=8;
        if(key>4096 || key>in.size()-at)return false;
        std::string name(reinterpret_cast<const char*>(in.data()+at),key);at+=key;
        if(size>in.size()-at || parsed.count(name))return false;
        parsed.emplace(std::move(name),Bytes(in.begin()+at,in.begin()+at+size));at+=size;
    }
    if(at!=in.size())return false;
    objects.swap(parsed);return true;
}
bool SaveArchive::encode(Bytes& out)const{
    if(objects.size()>4096)return false;
    size_t total=16;
    for(const auto& item:objects){
        if(item.first.size()>4096 || item.second.size()>limit || total>limit-8-item.first.size() || item.second.size()>limit-total-8-item.first.size())return false;
        total+=8+item.first.size()+item.second.size();
    }
    Bytes encoded;encoded.reserve(total);encoded.insert(encoded.end(),{'H','1','S','V'});append(encoded,1);append(encoded,objects.size());append(encoded,0);
    for(const auto& item:objects){append(encoded,item.first.size());append(encoded,item.second.size());encoded.insert(encoded.end(),item.first.begin(),item.first.end());encoded.insert(encoded.end(),item.second.begin(),item.second.end());}
    uint32_t check=crc(encoded.data()+16,encoded.size()-16);for(unsigned i=0;i<4;i++)encoded[12+i]=uint8_t(check>>(8*i));
    out.swap(encoded);return true;
}
}
