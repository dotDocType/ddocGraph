namespace Demo.Sql;

public class OmittedSchema
{
    public async Task Run()
    {
        await _db.QueryAsync<int>("SELECT * FROM Outro..Cliente");
        await _db.ExecuteAsync("DELETE FROM tempdb..#x");
    }
}
