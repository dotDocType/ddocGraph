namespace Demo.Sql;

public class Interpolation
{
    public async Task Rename(string batchItemId)
    {
        await _db.ExecuteAsync($"UPDATE dbo.BatchItem SET Ativo = 0 WHERE Id = '{batchItemId}'");
    }

    public async Task Filter(string ids)
    {
        await _db.QueryAsync<int>($"SELECT * FROM dbo.Item WHERE Id IN ({ids})");
    }

    public async Task Since(int minimo)
    {
        await _db.QueryAsync<int>("SELECT * FROM dbo.Item WHERE Valor > " + minimo);
    }

    public async Task NoTable(string codigo)
    {
        await _db.QueryAsync<int>($"SELECT 1 WHERE '{codigo}' = @p0");
    }

    public async Task DynamicTarget(string tabela, int id)
    {
        await _db.ExecuteAsync($"DELETE FROM DBO.{tabela} WHERE IdStore = {id}");
    }
}
