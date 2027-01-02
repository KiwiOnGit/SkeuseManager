#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define BATT_TEST
#include "skeuse_batt7.c"
/* simulated kernel + CoreFoundation */
struct o{int kind,refs,v;char s[40];struct o*k[16],*x[16];int n;}; static int live,opens,closes,fail,calls,sets; static int R[256]; static char seen[16][40]; static int val[16],nseen;
static struct o T={3,1,1},F={3,1,0}; CF kCFAllocatorDefault=0,kCFBooleanTrue=&T,kCFBooleanFalse=&F; const char kCFTypeDictionaryKeyCallBacks[1],kCFTypeDictionaryValueCallBacks[1]; io_t mach_task_self_=7;
static struct o*mk(int k){live++;struct o*p=calloc(1,sizeof*p);p->kind=k;p->refs=1;return p;}
CF CFStringCreateWithCString(CF a,const char*s,uint32_t e){struct o*p=mk(1);strcpy(p->s,s);return p;}
CF CFNumberCreate(CF a,long t,const void*v){struct o*p=mk(2);p->v=*(int*)v;return p;}
CF CFDictionaryCreateMutable(CF a,long c,const void*k,const void*v){return mk(4);}
void CFDictionarySetValue(CF d,CF k,CF v){struct o*p=(void*)d;((struct o*)k)->refs++;((struct o*)v)->refs++;p->k[p->n]=(void*)k;p->x[p->n++]=(void*)v;}
void CFRelease(CF q){struct o*p=(void*)q;if(--p->refs==0){for(int i=0;i<p->n;i++){CFRelease(p->k[i]);CFRelease(p->x[i]);}live--;free(p);}}
CF IOServiceMatching(const char*n){return n;} CF IORegistryEntryCreateCFProperty(io_t e,CF k,CF a,uint32_t o){return 0;}
io_t IOServiceGetMatchingService(io_t m,CF n){return !strcmp(n,"AppleARMPMUCharger")?20:!strcmp(n,"AppleHDQGasGaugeControl")?10:0;}
kr_t IOServiceOpen(io_t s,io_t t,uint32_t y,io_t*c){if(s!=10||t!=7||y)abort();opens++;*c=30;return 0;} kr_t IOServiceClose(io_t c){closes++;return 0;} kr_t IOObjectRelease(io_t o){return 0;}
kr_t IOConnectCallScalarMethod(io_t c,uint32_t s,const uint64_t*i,uint32_t n,uint64_t*o,uint32_t*m){calls++;if(c!=30||s!=8||n!=1||*m!=1)abort();if(fail){if(fail>0)fail--;return 0xe00002bc;}*o=R[*i];return 0;}
kr_t IORegistryEntrySetCFProperties(io_t e,CF d){struct o*p=(void*)d;if(e!=20)abort();sets++;nseen=p->n;for(int i=0;i<p->n;i++){strcpy(seen[i],p->k[i]->s);val[i]=p->x[i]->v;}return 0;}
unsigned sleep(unsigned s){return 0;}
static int g(const char*k){for(int i=0;i<nseen;i++)if(!strcmp(seen[i],k))return val[i];return -99999;}
static int bad; static void ok(int c,const char*w){printf("%s  %s\n",c?"PASS":"FAIL",w);bad+=!c;}
static void good(void){R[6]=2981;R[8]=3890;R[10]=0;R[16]=1030;R[18]=1600;R[20]=0x10000-250;R[22]=247;R[42]=310;}
int main(void){struct state s={0};s.last=-1;good();
 ok(batt_step(&s)==1&&g("CurrentCapacity")==1030&&g("MaxCapacity")==1600,"64% battery is published as 1030/1600 mAh");
 ok(g("Amperage")==-250&&g("Voltage")==3890&&g("Temperature")==2490&&g("TimeRemaining")==247&&g("CycleCount")==310,"current is signed; 298.1 K becomes 24.90 C");
 ok(g("AtCriticalLevel")==0,"not critical"); ok(live==0,"no leaked objects");
 fail=2;ok(batt_step(&s)==1,"two failed reads are retried");
 sets=0;fail=-1;for(int i=0;i<4;i++)batt_step(&s);ok(sets==0&&closes==0,"nothing is published when the chip doesn't answer");
 batt_step(&s);fail=0;ok(closes==1&&batt_step(&s)==1&&opens==2,"after 5 failures it reconnects and recovers");
 int*r[]={&R[8],&R[18],&R[16],&R[6],&R[10]};const char*w[]={"voltage","full charge","remaining charge","temperature","flags"};
 for(int i=0;i<5;i++){good();*r[i]=0xffff;sets=0;char m[60];sprintf(m,"garbage %s (0xffff) is rejected",w[i]);ok(!batt_step(&s)&&!sets,m);}
 good();R[18]=0;ok(!batt_step(&s),"full charge 0 doesn't divide by zero");
 good();R[10]=4;batt_step(&s);batt_step(&s);ok(!g("AtCriticalLevel"),"empty flag at 3890 mV is ignored");
 R[8]=3250;R[16]=5;batt_step(&s);ok(!g("AtCriticalLevel"),"one empty reading doesn't shut down");batt_step(&s);ok(g("AtCriticalLevel")==1,"two in a row: iOS is told to shut down");
 R[20]=900;batt_step(&s);ok(!g("AtCriticalLevel"),"charging clears it");
 good();for(int i=0;i<20000;i++)batt_step(&s);ok(live==0,"no leaks after 20,000 rounds");
 printf("%d failed\n",bad);return bad;}
