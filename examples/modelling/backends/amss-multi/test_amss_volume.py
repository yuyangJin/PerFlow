import unittest,tempfile,pathlib,struct
from amss_volume_model import features,invariant_coefficient,predict,family,observed

def geometry():return dict(processes=2,cells=128,blocks=2,grid=[2,1,1],ranks=[
    dict(rank=0,block_cells=100,halo_messages=[dict(peer=1,cells_per_variable=4)]),
    dict(rank=1,block_cells=120,halo_messages=[dict(peer=0,cells_per_variable=4)])])

class VolumeContracts(unittest.TestCase):
    def test_halo_incoming_outgoing_conserve(self):
        values=features(geometry())
        self.assertEqual(sum(v['halo_bytes_out'] for v in values),64)
        self.assertEqual([v['halo_bytes_in'] for v in values],[32,32])

    def test_dump_includes_ghost_storage_and_excludes_rank_zero(self):
        values=features(geometry())
        self.assertEqual([v['dump_bytes_out'] for v in values],[0,960])
        self.assertEqual([v['dump_bytes_in'] for v in values],[960,0])

    def test_nonconstant_multiplier_rejected(self):
        with self.assertRaisesRegex(ValueError,'not invariant'):invariant_coefficient([(24,1),(50,2)])

    def test_unexplained_communication_rejected(self):
        with self.assertRaisesRegex(ValueError,'contradicts'):invariant_coefficient([(1,0)])

    def test_invariant_integer_coefficient(self):self.assertEqual(invariant_coefficient([(0,0),(24,1),(48,2)]),24)

    def test_request_waits_are_not_payload_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory);header=bytearray(64);struct.pack_into('<IH',header,0,0x504c4d50,1);struct.pack_into('<I',header,12,1)
            name=b'/tmp/ABE';entry=struct.pack('<QQB7xII',0x400000,0x500000,1,len(name),0)
            (path/'perflow_comm_rank_0.libmap').write_bytes(header+entry+name)
            (path/'perflow_comm_rank_0.ctx.txt').write_text('# contexts: 1 calls: 2 sampled: 2 dropped_records: 0\n'
                '0 MPI_Waitall 2 2 2 1 0 0 0.1 0.1 0.1 0.1 14 1 0x417abe\n')
            row=next(iter(observed(path,1)['ranks'][0].values()))
            self.assertEqual(row['calls'],2);self.assertEqual(row['bytes'],0)

    def test_unallocated_block_rejected(self):
        value=geometry();value['blocks']=1
        with self.assertRaisesRegex(ValueError,'one static block'):features(value)

    def test_new_operation_rejected(self):
        with self.assertRaisesRegex(ValueError,'Unsupported'):family('MPI_Comm_split')

if __name__=='__main__':unittest.main(verbosity=2)
