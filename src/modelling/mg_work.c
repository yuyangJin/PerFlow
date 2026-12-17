#include <linux/perf_event.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <time.h>
#include <mpi.h>

static int fd=-1, active, step=-1;
static FILE *output;
static long long initial[64];
static double started[64];
static double clock_s(void){struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t); return t.tv_sec+t.tv_nsec*1e-9;}
static long long instructions(void){
    struct {long long value, enabled, running;} c;
    if(read(fd,&c,sizeof c)!=sizeof c || c.enabled!=c.running) abort();
    return c.value;
}
void mg_step_(int *n){step=*n;}
void __real_timer_start_(int*);
void __real_timer_stop_(int*);
void __wrap_timer_start_(int *n){
    if(*n==1){
        struct perf_event_attr a={0}; a.type=PERF_TYPE_HARDWARE;a.size=sizeof a;
        a.config=PERF_COUNT_HW_INSTRUCTIONS;a.exclude_kernel=1;a.exclude_hv=1;
        a.read_format=PERF_FORMAT_TOTAL_TIME_ENABLED|PERF_FORMAT_TOTAL_TIME_RUNNING;
        fd=syscall(__NR_perf_event_open,&a,0,-1,-1,0);
        if(fd<0){perror("perf_event_open");abort();}
        char name[64]; snprintf(name,sizeof name,"work-%s.csv",getenv("OMPI_COMM_WORLD_RANK"));
        output=fopen(name,"wx");if(!output)abort();
        fputs("step,timer,instructions,seconds,peer,tag,bytes\n",output);
        active=1;step=0;
    }
    __real_timer_start_(n);
    if(active){initial[*n]=instructions();started[*n]=clock_s();}
}
void __wrap_timer_stop_(int *n){
    if(active){
        double elapsed=clock_s()-started[*n];long long count=instructions()-initial[*n];
        fprintf(output,"%d,%d,%lld,%.9g,-1,0,0\n",step,*n,count,elapsed);
        if(*n==1){active=0;fclose(output);close(fd);}
    }
    __real_timer_stop_(n);
}
void __real_mpi_send_(void*,int*,MPI_Fint*,int*,int*,MPI_Fint*,int*);
void __wrap_mpi_send_(void *buf,int *n,MPI_Fint *dt,int *peer,int *tag,MPI_Fint *comm,int *err){
    __real_mpi_send_(buf,n,dt,peer,tag,comm,err);
    if(active){int width;PMPI_Type_size(PMPI_Type_f2c(*dt),&width);
        fprintf(output,"%d,0,0,0,%d,%d,%lld\n",step,*peer,*tag,(long long)width * *n);}
}
