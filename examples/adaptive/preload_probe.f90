! Legacy Fortran MPI bindings, without linking any PerFlow library.
program preload_fortran_probe
  implicit none
  include 'mpif.h'
  integer :: ierr, rank, i
  double precision :: x
  call MPI_INIT(ierr)
  call MPI_COMM_RANK(MPI_COMM_WORLD,rank,ierr)
  x=0.0d0
  do i=1,20000000
    x=x+sin(dble(i)*1.0d-7)
  end do
  print *, 'FORTRAN_PRELOAD_PROBE',rank,x
  call MPI_FINALIZE(ierr)
end program preload_fortran_probe
